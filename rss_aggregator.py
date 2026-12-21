#!/usr/bin/env python3
# Auth: hitem and chaseek
import asyncio
import aiohttp
import feedparser
from copy import deepcopy
from lxml import etree
import datetime
import calendar
import html
import os
import re
from urllib.parse import parse_qs, unquote, urlparse
from email.utils import parsedate_to_datetime

ATOM_NS = "http://www.w3.org/2005/Atom"
CONTENT_NS = "http://purl.org/rss/1.0/modules/content/"
ORIGINAL_NS = "https://chaseek1er.github.io/rss-aggregator/ns"
FEED_DESCRIPTION = "Chaseek's aggregated RSS feed"

# Set to True for appending, False for overwriting
append_mode = True
# Set the maximum age for entries in days when in append mode
max_age_days = 365

# Exclude new articles matching any of these case-insensitive regular expressions.
title_exclusion_patterns = [r"sponso"]
author_exclusion_patterns = [r"sponso"]

# Set the output file name and state file
output_file = "aggregated_feed.xml"
processed_links_file = "processed_links.txt"

# Define the time threshold: only process entries from the last 364 days.
recent_time_threshold = datetime.datetime.now(
    datetime.timezone.utc) - datetime.timedelta(days=364)

# Helper to normalize URLs (remove fragments, queries, and trailing slashes)
def normalize_url(url: str) -> str:
    parsed = urlparse(url.strip())
    return parsed._replace(fragment="", query="").geturl().rstrip("/")

def load_feed_urls():
    urls = []
    for line_number, line in enumerate(os.environ.get("RSS_FEED_URLS", "").splitlines(), 1):
        url = line.strip()
        if not url:
            continue
        try:
            parsed = urlparse(url)
            valid = (
                parsed.scheme in ("http", "https")
                and parsed.hostname
                and not any(char.isspace() for char in url)
            )
            _ = parsed.port
        except ValueError:
            valid = False
        if not valid:
            raise ValueError(f"Invalid RSS_FEED_URLS URL on line {line_number}")
        urls.append(url)
    if not urls:
        raise ValueError("Set RSS_FEED_URLS to at least one feed URL, one per line.")
    return urls

def parse_source_feed(content, url):
    parsed_url = urlparse(url)
    base_url = parsed_url._replace(
        netloc=parsed_url.netloc.rsplit("@", 1)[-1],
        query="",
        fragment="",
    ).geturl()
    parser = etree.XMLParser(
        resolve_entities=False, no_network=True, strip_cdata=False
    )
    root = etree.fromstring(content, parser, base_url=base_url)
    feed = feedparser.parse(
        content,
        response_headers={"content-location": base_url},
        sanitize_html=False,
    )
    if root.tag == f"{{{ATOM_NS}}}feed":
        source_items = root.findall(f"{{{ATOM_NS}}}entry")
    elif root.tag == "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}RDF":
        source_items = root.findall("{http://purl.org/rss/1.0/}item")
    else:
        source_items = root.findall("./channel/item")

    if len(source_items) != len(feed.entries):
        raise ValueError(
            f"Cannot preserve source fields for {parsed_url.hostname}: "
            f"{len(source_items)} XML items, {len(feed.entries)} parsed entries"
        )

    secrets = parse_qs(parsed_url.query).get("rsskey", [])
    for entry, source_item in zip(feed.entries, source_items):
        if any(isinstance(node, etree._Entity) for node in source_item.iter()):
            raise ValueError(
                f"Cannot preserve unresolved XML entities from {parsed_url.hostname}"
            )
        source_xml = etree.tostring(source_item, encoding="unicode", with_tail=False)
        decoded_xml = unquote(html.unescape(source_xml))
        decoded_entry = unquote(html.unescape(str(entry)))
        if (re.search(r"[?&]rsskey=", decoded_xml, re.IGNORECASE)
                or any(
                    secret and (secret in decoded_xml or secret in decoded_entry)
                    for secret in secrets
                )):
            raise ValueError(
                f"Refusing to publish feed credentials from {parsed_url.hostname}"
            )
        entry["_source_item"] = source_item
        entry["_source_xml"] = source_xml
    return feed

# Read previously processed links
try:
    with open(processed_links_file, "r") as processed_links_input:
        processed_links = set(
            normalize_url(line.split()[1])
            for line in processed_links_input
            if line.strip()
        )
except FileNotFoundError:
    processed_links = set()

# Asynchronous function to fetch RSS feed content
async def fetch_rss_feed(url, session):
    separator = "&" if "?" in url else "?"
    cache_buster = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
    fetch_url = f"{url}{separator}_cb={cache_buster}"
    source_domain = urlparse(url).hostname

    for attempt_url in (fetch_url, url):
        try:
            async with session.get(attempt_url, timeout=10) as response:
                if response.status == 200:
                    content = await response.read()
                    try:
                        return parse_source_feed(content, url)
                    except etree.XMLSyntaxError:
                        raise ValueError(
                            f"Cannot preserve invalid XML from {source_domain}"
                        ) from None

                print(f"Error fetching {source_domain}: HTTP {response.status}")
        except (aiohttp.ClientError, asyncio.TimeoutError, UnicodeError) as e:
            print(f"Error fetching {source_domain}: {type(e).__name__}")

    return None

# Convert struct_time to datetime with UTC timezone
def struct_time_to_datetime(t):
    timestamp = calendar.timegm(t)
    return datetime.datetime.fromtimestamp(timestamp, tz=datetime.timezone.utc)

def compile_exclusion_patterns(patterns, field):
    compiled = []
    for pattern in patterns:
        try:
            compiled.append(re.compile(pattern, re.IGNORECASE))
        except re.error as exc:
            raise ValueError(f"Invalid {field} filter regex {pattern!r}: {exc}") from exc
    return compiled

def is_excluded(entry, title_filters, author_filters):
    title = entry.get("title", "")
    if any(pattern.search(title) for pattern in title_filters):
        return True

    authors = [entry.get("author", "")]
    for author in entry.get("authors", []):
        authors.extend((author.get("name", ""), author.get("email", "")))
    return any(pattern.search(author) for pattern in author_filters for author in authors)

# Main asynchronous function to process RSS feeds
async def process_feeds():
    title_filters = compile_exclusion_patterns(title_exclusion_patterns, "title")
    author_filters = compile_exclusion_patterns(author_exclusion_patterns, "author")
    rss_feed_urls = load_feed_urls()
    async with aiohttp.ClientSession() as session:
        tasks = [fetch_rss_feed(url, session) for url in rss_feed_urls]
        feeds = await asyncio.gather(*tasks)

        # Gather all entries from all feeds
        all_entries = []
        for feed_url, feed in zip(rss_feed_urls, feeds):
            if feed and feed.entries:
                parsed_url = urlparse(feed_url)
                source_domain = parsed_url.hostname or parsed_url.netloc
                all_entries.extend(
                    (source_domain, entry) for entry in feed.entries
                    if not is_excluded(entry, title_filters, author_filters)
                )

        # Remove duplicates from the current run and ignore already processed links
        deduped_entries = {}
        for source_domain, entry in all_entries:
            if hasattr(entry, "link"):
                norm_link = normalize_url(entry.link)
                if norm_link not in processed_links:
                    deduped_entries.setdefault(norm_link, (source_domain, entry))
        unique_entries = list(deduped_entries.values())

        # Filter for recent entries using the published time
        recent_entries = []
        for source_domain, entry in unique_entries:
            date_struct = getattr(entry, "published_parsed", None) or getattr(
                entry, "updated_parsed", None
            )
            if not date_struct:
                continue
            entry_datetime = struct_time_to_datetime(date_struct)
            if entry_datetime >= recent_time_threshold:
                recent_entries.append((source_domain, entry))

        # Sort entries by published time, most recent first
        new_entries = sorted(
            recent_entries,
            key=lambda source_entry: (
                getattr(source_entry[1], "published_parsed", None)
                or getattr(source_entry[1], "updated_parsed", None)
            ),
            reverse=True,
        )

        # Append new links to processed_links.txt immediately
        with open(processed_links_file, "a") as processed_links_output:
            for _, entry in new_entries:
                date_struct = getattr(entry, "published_parsed", None) or getattr(
                    entry, "updated_parsed", None
                )
                timestamp = struct_time_to_datetime(date_struct).strftime(
                    "%Y-%m-%dT%H:%M:%S"
                )
                processed_links_output.write(
                    f"{timestamp} {normalize_url(entry.link)}\n"
                )

        # Update the aggregated XML feed with the new entries
        update_feed(new_entries)
        return new_entries

# Function to update or create the XML feed
def update_feed(new_entries):
    now = datetime.datetime.now(datetime.timezone.utc)
    existing_links = set()
    changed = False

    if append_mode and os.path.exists(output_file):
        # Load existing feed if appending
        tree = etree.parse(output_file)
        root = tree.getroot()
        channel = root.find("channel")

        # Prune old items from the existing XML when appending, using max_age_days
        cutoff = now - datetime.timedelta(days=max_age_days)

        # Iterate over a copy since we may remove elements
        for item in list(channel.findall("item")):
            link_text = item.findtext("link") or ""
            if link_text:
                existing_links.add(normalize_url(link_text))

            pub_text = item.findtext("pubDate") or ""
            if not pub_text:
                continue

            try:
                dt = parsedate_to_datetime(pub_text)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=datetime.timezone.utc)
                else:
                    dt = dt.astimezone(datetime.timezone.utc)

                if dt < cutoff:
                    channel.remove(item)
                    changed = True
            except (TypeError, ValueError, OverflowError):
                # If pubDate isn't parseable, keep the item (avoid accidental deletions)
                continue
    else:
        # Otherwise, create a new feed structure
        root = etree.Element("rss", version="2.0", nsmap={"content": CONTENT_NS})
        channel = etree.SubElement(root, "channel")
        etree.SubElement(channel, "title").text = "RSS Aggregator Feed"
        etree.SubElement(
            channel, "link"
        ).text = "https://chaseek1er.github.io/rss-aggregator/aggregated_feed.xml"

    description = channel.find("description")
    if description is None:
        description = etree.SubElement(channel, "description")
    if description.text != FEED_DESCRIPTION:
        description.text = FEED_DESCRIPTION
        changed = True

    content_namespace = root.nsmap.get("content")
    if content_namespace is not None and content_namespace != CONTENT_NS:
        raise ValueError("The feed's content prefix is bound to another namespace")
    if content_namespace is None or any(
        root.nsmap.get(element.prefix) != CONTENT_NS
        for element in root.iter(f"{{{CONTENT_NS}}}encoded")
    ):
        new_root = etree.Element(
            root.tag, attrib=dict(root.attrib), nsmap={**root.nsmap, "content": CONTENT_NS}
        )
        new_root.text = root.text
        new_root.tail = root.tail
        new_root.extend(list(root))
        root = new_root
        channel = root.find("channel")
        changed = True

    # Only update lastBuildDate if the feed content actually changes
    last_build_date = channel.find("lastBuildDate")
    if last_build_date is None:
        last_build_date = etree.SubElement(channel, "lastBuildDate")
        changed = True

    # Add new entries to the feed
    for source_domain, entry in new_entries:
        if not hasattr(entry, "title") or not hasattr(entry, "link"):
            continue

        norm_link = normalize_url(entry.link)

        # Extra safety in append mode: don't add an item that already exists in the XML
        if append_mode and norm_link in existing_links:
            continue

        item = etree.SubElement(channel, "item")
        changed = True
        etree.SubElement(item, "title").text = (
            f"[{source_domain}] {entry.title or ''}"
        )
        etree.SubElement(item, "link").text = entry.link

        # Track link once inserted
        if append_mode:
            existing_links.add(norm_link)

        pubdate = getattr(entry, "published", None) or getattr(
            entry, "updated", None) or ""
        etree.SubElement(item, "pubDate").text = pubdate
        etree.SubElement(item, "guid", isPermaLink="false").text = (
            entry.id if hasattr(entry, "id") else entry.link
        )

        if "summary" in entry:
            summary = entry.summary
            if entry.get("summary_detail", {}).get("type") == "text/plain":
                summary = html.escape(summary)
            etree.SubElement(item, "description").text = summary

        for content in entry.get("content", []):
            value = content.get("value", "")
            if content.get("type") == "text/plain":
                value = html.escape(value)
            etree.SubElement(
                item, f"{{{CONTENT_NS}}}encoded"
            ).text = value

        source_item = entry["_source_item"]
        if source_item.tag == f"{{{ATOM_NS}}}entry":
            for author in entry.get("authors", []):
                if author.get("name"):
                    etree.SubElement(
                        item, "{http://purl.org/dc/elements/1.1/}creator"
                    ).text = author["name"]
            for category in entry.get("tags", []):
                if category.get("term"):
                    etree.SubElement(item, "category").text = category["term"]
        else:
            for name, value in source_item.attrib.items():
                item.set(name, value)
            standard_fields = {
                "title", "link", "pubDate", "guid", "description",
                f"{{{CONTENT_NS}}}encoded",
            }
            for child in source_item:
                if child.tag not in standard_fields:
                    item.append(deepcopy(child))

        etree.SubElement(item, f"{{{ORIGINAL_NS}}}original").text = entry["_source_xml"]

    if changed:
        last_build_date.text = now.strftime("%a, %d %b %Y %H:%M:%S GMT")

        # Write the updated feed to file only when content changed
        with open(output_file, "wb") as feed_file:
            feed_file.write(
                etree.tostring(
                    root, encoding="utf-8", xml_declaration=True
                )
            )
    else:
        print("No feed changes; aggregated_feed.xml was not rewritten.")

if __name__ == "__main__":
    print(f"Run started at {datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}")
    run_entries = asyncio.run(process_feeds())

    if "GITHUB_ENV" in os.environ:
        with open(os.environ["GITHUB_ENV"], "a") as github_env_file:
            github_env_file.write(f"RSS_FEED_ENTRIES={len(run_entries)}\n")
    else:
        print(f"RSS_FEED_ENTRIES={len(run_entries)}")
