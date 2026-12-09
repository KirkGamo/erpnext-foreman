# Design prototypes

`panel-prototype.html` is a static prototype of the Foreman panel inside a mock of ERPNext Desk. Open it straight from disk in any current browser; it works offline (Inter loads from rsms.me when online, otherwise the Frappe font stack is used).

The control strip at the bottom switches state, theme, width and motion, and mirrors them in the URL hash, so a view can be linked directly: `#state=docket&theme=dark&width=390&motion=reduced`.

- `state`: `empty`, `working`, `answer`, `docket`, `docket-submit`, `receipt`, `error-permission`, `error-model`, `error-validation`, `closed`
- `theme`: `light` or `dark`; `width`: `1440`, `1024` or `390`; `motion=reduced` makes all motion instant (the OS setting does the same)
