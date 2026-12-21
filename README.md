# RSS Aggregator

A simple GitHub Actions RSS feed aggregator.

It runs on a schedule, collects new items, writes them to
`aggregated_feed.xml`, tracks processed links in `processed_links.txt`, and
publishes the result with GitHub Pages.

With the RSS aggregator, newly collected item titles are prefixed with the
source feed's hostname (for example, `[www.example.com] Original title`).
Items already in `aggregated_feed.xml` are kept as-is.
Source summaries and full article content, including HTML, are retained without
truncation when provided by the source. Relative links in HTML are resolved
against the source feed. RSS item metadata is copied into the aggregated item;
the complete original RSS item or Atom entry is also stored as XML text in the
`original` element in the `https://chaseek1er.github.io/rss-aggregator/ns`
namespace. It includes the unprefixed original title and fields that do not map
directly to RSS. The RSS content namespace is declared on the feed root for
reader compatibilitey. Sources with invalid XML or item counts
that cannot be matched are rejected rather than silently dropping fields.

---

## What this is for

Use this to combine one or more RSS sources into a feed for RSS readers.

The generated feed URL will look like this:

```text
https://<username>.github.io/<repo-name>/aggregated_feed.xml
```

Example:

```text
https://chaseek1er.github.io/rss-aggregator/aggregated_feed.xml
```

---

## Files used

| File | Purpose |
| --- | --- |
| `rss_aggregator.py` | Aggregates RSS feeds |
| `aggregated_feed.xml` | The generated RSS/XML feed |
| `processed_links.txt` | Tracks processed article links |
| `.github/workflows/rss_aggregator.yml` | Workflow and Pages deploy |
| `requirements.txt` | Python dependencies |

---

## Setup guide

### 1. Create a GitHub repository

Create a new public GitHub repository, for example:

```text
rss-aggregator
```

Upload the project files to the repository.

---

### 2. Enable GitHub Pages

Go to:

```text
Repository -> Settings -> Pages
```

Set:

```text
Build and deployment -> Source -> GitHub Actions
```

This lets the workflow deploy the generated feed to GitHub Pages.

Your Pages site will be:

```text
https://<username>.github.io/<repo-name>/
```

Your feed URL will be:

```text
https://<username>.github.io/<repo-name>/aggregated_feed.xml
```

---

### 3. Update the feed link in the script

Open `rss_aggregator.py`.

Find the `link` field:

```python
etree.SubElement(channel, "link").text = "https://<username>.github.io/<repo name>/aggregated_feed.xml"
```

Replace it with your real feed URL.

Example:

```python
etree.SubElement(channel, "link").text = "https://hitem.github.io/rss-aggregator/aggregated_feed.xml"
```

---

### 4. Configure RSS aggregation

Open:

```text
.github/workflows/rss_aggregator.yml
```

The workflow runs the RSS aggregator:

```yaml
- name: Run RSS aggregator script
  run: python rss_aggregator.py
```

Create a GitHub Actions secret named `RSS_FEED_URLS` under **Settings -> Secrets
and variables -> Actions**. Enter the complete list of feed URLs, one per line:

```text
https://example.com/feed
https://another.example/feed?key=your-key
```

Include the complete Next.ink URL with its `rsskey`. This secret replaces
`NEXT_INK_FEED_URL`; the old secret is no longer read. Add every existing feed
to the new secret before deploying this change. GitHub does not reveal the
value of an existing secret, so use your saved Next.ink URL when creating it.
For local runs, set the `RSS_FEED_URLS` environment variable in the same format.
An empty list or invalid URL stops the run before fetching any feeds.

Feed error logs show the source hostname, but not the full URL. Source hostnames
and article information are also visible in the public aggregated feed, and
previously committed URLs remain in Git history. Do not assume other credentials
in source content are protected: the existing
publication check specifically guards the Next.ink `rsskey`.

---

### Filter articles by title or author

Edit `title_exclusion_patterns` and `author_exclusion_patterns` near the top of
`rss_aggregator.py`. Each list accepts multiple Python regular expressions:

```python
title_exclusion_patterns = [r"sponso", r"another title pattern"]
author_exclusion_patterns = [r"sponso", r"another author pattern"]
```

The defaults exclude titles and authors containing `sponso`, including
`[Sponso]`. Matching is case-insensitive, applies to every source, and searches
within the original title and each available author name or email. An article
is ignored if any pattern matches. Empty lists disable the corresponding filter;
an invalid expression stops the run with an error.

Filters apply only to newly collected articles, before their links are recorded.
Articles already present in the aggregate are not removed.

---

### 5. Choose feed mode

Open `rss_aggregator.py`.

#### Aggregate mode

Use this when your external tool reads the whole feed each time.

```python
append_mode = False
```

Good for tools where the ingestion is triggered elsewhere and reads the full `aggregated_feed.xml`.

#### Append mode

Use this when your external tool checks for newly added RSS items.

```python
append_mode = True
max_age_days = 365
```

Good for Feedly, Teams, Power Automate, or other tools that look for new RSS entries.

`max_age_days` controls how long items stay in `aggregated_feed.xml`.

---

### 6. Run the workflow

Go to:

```text
Repository -> Actions -> RSS Aggregator -> Run workflow
```

After the run completes, open:

```text
https://<username>.github.io/<repo-name>/aggregated_feed.xml
```

You should see the generated XML feed.

---

## Use the feed in other tools

Use this URL:

```text
https://<username>.github.io/<repo-name>/aggregated_feed.xml
```

---

## GitHub Actions permissions

The workflow needs permission to commit updated files and deploy GitHub Pages.

The workflow should include:

```yaml
permissions:
  contents: write
  pages: write
  id-token: write
```

If commits or deployment fail, check:

```text
Repository -> Settings -> Actions -> General -> Workflow permissions
```

Make sure GitHub Actions has write access.

More info:

```text
https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository#setting-the-permissions-of-the-github_token-for-your-repository
```

Use as few permissions as possible for your project.

---

## Timing and frequency

Timing has three parts:

| Setting | Where | Purpose |
| --- | --- | --- |
| `recent_time_threshold` | Python scripts | Lookback window |
| Cron schedule | Workflow | How often GitHub Actions runs |
| Ingestion frequency | RSS reader / automation | How often the reader checks |

### Default hourly setup

In the Python script:

```python
recent_time_threshold = datetime.datetime.now(
    datetime.timezone.utc) - datetime.timedelta(days=364)
```

In the workflow:

```yaml
schedule:
  - cron: "37 * * * *"
```

Recommended external ingestion frequency:

```text
1 hour
```

The collection window should overlap the workflow and ingestion intervals to
avoid missed items.

### Monthly-style setup

Example:

```text
time_threshold: 60 days
Cron job interval: 30 days
Ingestion frequency: 30 days
```

Note: with `append_mode = False`, the first run can collect a large window of items.

With `append_mode = True`, the feed only appends items found inside the
configured script window, so the first run will not dump a large historical
backlog.

To start a new feed history, remove `aggregated_feed.xml` and
`processed_links.txt` before running the aggregator. Only articles still
available in the source feeds can be collected again.

---

## Avoid noisy GitHub notifications

If you fork or watch this repository and run the workflow often, GitHub
notifications can become noisy.

For your own sanity, adjust your notification settings.

If you run the workflow every hour with `append_mode = false`, it can get very chatty.
