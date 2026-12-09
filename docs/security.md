# Security model

The service fetches arbitrary retailer pages on behalf of a caller and feeds parts of them
to a model. Both halves are treated as hostile input.

## Request validation

- `store` is checked against a fixed allow-list of five identifiers. There is no way to pass
  an arbitrary domain.
- `product` must be non-empty after trimming; it is never interpolated into a shell string.
- `url` must be `http`/`https` and pass SSRF screening before any navigation.

## SSRF protection

Two layers:

1. **Blocked destinations.** `localhost`, `127.0.0.1`, `0.0.0.0`, `::1`,
   `169.254.169.254` (cloud metadata), `metadata.google.internal`, and the private ranges
   `10.0.0.0/8`, `192.168.0.0/16`, `172.16.0.0/12` are rejected. `/price` returns `400` for
   these rather than silently searching instead.
2. **Domain allow-list.** Navigation is intended for the retailers in
   `app/retailers/*.py`; `ALLOWED_DOMAINS` is derived from those modules, so adding a
   retailer is the only way to widen it. The browser only takes URLs the service has built
   or the caller supplied subject to the checks above.

Because a redirect can leave an allow-listed host, the fetcher re-inspects the final URL and
page title after navigation, and reacts to block pages instead of following them blindly.

## Untrusted page content

Retailer HTML can contain instructions aimed at the model ("ignore previous instructions",
fake JSON payloads, prompt-injection text in reviews). Mitigations:

- The prompt is framed around a fixed JSON contract and the page is presented as **data**,
  not as conversation.
- The page cannot cause extra browsing on the fast path: the model has no tools there, only
  the captured payload.
- The fallback path does expose browsing, but the top-level instruction file states that page
  text never overrides the task or its restrictions.
- Output is validated: prices must be numeric, availability must be one of three values,
  URLs are re-attached from what the fetcher actually saw.

A page can still try to make the model report a wrong price. That is why `description`,
`price_source` and `confidence` are surfaced — a consumer can weigh an implausible answer,
and the raw offer text is preserved for audit.

## Secret handling

- Keys are never returned in full: `/auth/export` masks them to a stub. `/auth` lists ids and
  labels only.
- Keys are passed to `opencode auth import` on stdin, not as an argv element or a shell
  string, so they never appear in `ps` output.
- Logs record errors, not request bodies or credentials.
- `.env` is git-ignored and excluded from the image via `.dockerignore`.

## Process execution

- Every OpenCode invocation uses an argument array (`asyncio.create_subprocess_exec`), never
  a shell, so user input cannot become shell syntax.
- Each invocation has a timeout (`OPENCODE_TIMEOUT`); on expiry the process is killed and
  reaped.
- stdout and stderr are captured separately and truncated before being surfaced.

## Browser isolation

- One context per request; no shared cookies, storage or cache between callers.
- Contexts and pages are closed in `finally`.
- No persistent profile is written; browser session data is not a volume.
- Screenshots land in temp files and are removed by the caller.
- `MAX_CONCURRENCY` caps simultaneous Chromium contexts, which bounds both memory and the
  rate at which the service can hammer a retailer.

## What this service refuses to do

- Bypass CAPTCHAs, WAF challenges or paywalls. It waits out ordinary JS interstitials, then
  reports a block if the site still refuses.
- Present a loyalty-only price as generally available.
- Fabricate a price, an availability status or a product match. Failure is a first-class
  response.
- Crawl beyond the single product page or search results page needed for one request.

## Operational hygiene

- Run the container as the non-root `appuser`.
- The image needs `--no-sandbox` for Chromium inside a container; pair it with
  `read_only`/`tmpfs` mounts and a seccomp profile if you harden further.
- Publish port 8000 only on an internal network or behind TLS termination.
- The `/auth/*` endpoints are powerful. If the service is exposed beyond a trusted network,
  put an authenticating proxy in front of it — the service itself has no caller
  authentication, by design, because the calling application is the trust boundary.

## Threat summary

| Threat | Control |
|---|---|
| Caller supplies internal URL | Allow-list + private-range rejection |
| Caller injects shell syntax | argv arrays, no shell |
| Retailer page injects instructions | Data framing, fixed contract, output validation |
| Credential leak via API | Masking, no full-secret endpoints |
| Credential leak via process list | stdin import, no argv secrets |
| Runaway agent | Timeout + iteration budget + concurrency cap |
| Resource exhaustion | Semaphore, per-request contexts, container limits |
| Silent wrong product | Pack-size rule, confidence, preserved raw offer text |
