# 0009. An escape-first Markdown renderer with DOMPurify behind it

Status: accepted

## Context

Answers are Markdown written by a model that reads untrusted record text. The plan was to use Desk's bundled Showdown converter and sanitise the result, but a converter that passes raw HTML through makes the sanitiser the only defence, and re-rendering on each streamed piece of text must stay fast.

## Decision

The panel has its own renderer (`markdown.js`) for the subset the panel needs: paragraphs, lists, emphasis, code, quotes, tables and links. It escapes every piece of model text first and writes only tags from a fixed allowlist; raw HTML shows as text, links survive only when they point inside Desk, and every pass is linear in the length of the text. The output then passes through DOMPurify with the same allowlist.

## Consequences

- Two independent layers stand between model text and the page, and a mistake in one is caught by the other.
- The renderer is tested in Node, including a fuzz test and timing tests; DOMPurify is exercised in the panel harness.
- Markdown features outside the subset render plainly, and the renderer is code this project maintains.
