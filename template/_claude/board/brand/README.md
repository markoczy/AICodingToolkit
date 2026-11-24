# Board branding (optional)

Images in this folder give the web board the project's look. Nothing is configured: the board uses a file when
it exists under one of these names and keeps its plain look otherwise. A file dropped in shows on the next
reload of the page.

| File | Used as |
|---|---|
| `mark.svg` (or `mark.png`, `mark.webp`) | the image before the title in the header, shown at 24 x 24 px; it replaces the coloured square |
| `favicon.ico`, `favicon.svg`, `favicon.png` | the browser tab's icons, every one that exists; without any, the mark |
| `background.webp` (or `background.jpg`, `background.jpeg`, `background.png`) | art fixed behind every page. Next to a `background.webp`, a `background.jpg` is the fallback for browsers without WebP |

The art lies under a veil of the page colour and the header turns translucent over it; columns, cards and the
task and plan pages stay opaque, so text never sits on the picture. A dark, quiet picture of about 1920 x 1080
(100 to 200 KB) works in both themes. The board's two colours are not set here: they are the harness answers
`color_primary` and `color_accent`, written into `taskboard/web/static/base.css`.

Only the names above are served (at `/brand/<name>`); anything else in this folder is ignored. The images are
versioned with the project like the rest of the board.
