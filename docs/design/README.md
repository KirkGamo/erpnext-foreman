# Design prototypes

`panel-prototype.html` is a static prototype of the Foreman panel inside a mock of ERPNext Desk. Open it straight from disk in any current browser. It fetches nothing: text uses the Frappe font stack (Inter when it is installed locally).

The control strip at the bottom switches state, theme, width and motion, and mirrors them in the URL hash, so a view can be linked directly: `#state=docket&theme=dark&width=390&motion=reduced`.

- `state`: `empty`, `working`, `answer`, `scrolled`, `stopped`, `docket`, `docket-submit`, `receipt`, `discarded`, `draft-discarded`, `docket-expired`, `action-failed`, `error-permission`, `error-model`, `session-closed`, `drawer-closed`
- `theme`: `light` or `dark`; `width`: `1440`, `1024` or `390`; `motion=reduced` makes all motion instant (the OS setting does the same)

The Desk page around the panel is a mock, there to give the panel context. It shows the launcher in a top bar; ERPNext 16.65 has no top bar, so in the app the launcher is a row in the sidebar. The panel itself is the design reference.
