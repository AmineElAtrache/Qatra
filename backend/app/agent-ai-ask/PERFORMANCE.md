# Ask Qatra performance

Run `alembic upgrade head` from the backend before deploying the API. Open
**Ask Qatra → Performances** as a farmer. Each view covers one owned plot.
Use **Utile** or **Pas utile** on a new answer to rate it. Select the same
choice again to remove the rating.

## What is measured

- Each completed plot Ask request writes one observation. Older replies have
  no backfilled timings. Requests that fail before producing a response are
  outside this dashboard. Use the API HTTP metrics for those failures.
- Latency starts at route entry and ends after response validation. It
  includes history reads, inference and retries. It excludes authentication
  dependencies, the final database write and browser transport. The dashboard
  reports nearest-rank p50 and p95.
- Attempts count outgoing provider requests, including retries and second
  calls after topic selection. Token totals add Gemini totalTokenCount, Grok
  total_tokens or the sum of Ollama prompt_eval_count and eval_count. Missing
  usage lowers coverage. Rejected drafts can still consume reported tokens.
- Fallback rate divides fallback answers by completed answers. Direct local
  answers are separate. A provider retry that succeeds does not count as a
  fallback. Rejected drafts indicate a validation event, not proven errors in
  answers delivered to users.
- Helpfulness is positive ratings divided by submitted ratings. Unrated
  answers are excluded. No automated factual accuracy score is inferred.

## Access and retention

`GET /api/v1/plots/{id}/ask/performance?days=7` returns up to 500 recent samples
for 1, 7 or 30 rolling days. The browser refreshes every 30 seconds.
`PUT /api/v1/plots/{id}/ask/feedback/{metric_id}` accepts a nullable boolean
named `helpful`. Both operations check ownership.

Observations contain identifiers, a timestamp, source, provider, counters,
reason codes and optional rating. They contain no conversation text.
Clearing a conversation detaches turn IDs and keeps observations. Deleting the
plot cascades to its observations. The display window is not a deletion policy.
