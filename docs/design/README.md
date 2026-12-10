# Design prototypes and the panel harness

## Prototype

`panel-prototype.html` is a static prototype of the Foreman panel inside a mock of ERPNext Desk. Open it straight from disk in any current browser. It fetches nothing: text uses the Frappe font stack (Inter when it is installed locally).

The control strip at the bottom switches state, theme, width and motion, and mirrors them in the URL hash, so a view can be linked directly: `#state=docket&theme=dark&width=390&motion=reduced`.

- `state`: `empty`, `working`, `answer`, `scrolled`, `stopped`, `docket`, `docket-submit`, `receipt`, `discarded`, `draft-discarded`, `docket-expired`, `action-failed`, `error-permission`, `error-model`, `session-closed`, `drawer-closed`
- `theme`: `light` or `dark`; `width`: `1440`, `1024` or `390`; `motion=reduced` makes all motion instant (the OS setting does the same)

The Desk page around the panel is a mock, there to give the panel context. It shows the launcher in a top bar; Desk in Frappe 16.65 has no top bar, so in the app the launcher is a row in the sidebar. The panel itself is the design reference.

## Panel harness

`tests/harness/` runs the real panel bundle outside ERPNext. It loads the built JavaScript and stylesheet, Desk's own stylesheet, a stub of the parts of `frappe` the panel uses (`call`, `realtime`, `session`, `boot`, `get_route`, `__`) and a player that replays recorded `foreman_event` sequences against it. Nothing calls a model or a site.

Build it (needs Docker and the `foreman-erpnext:dev` image; it copies the working tree, installs the app's `package.json` dependencies with `yarn install --frozen-lockfile` as the image build does, and runs `bench build --app foreman` in a throwaway container, so the running stack is untouched). It prints the size of each built file:

```sh
tests/harness/build.sh /path/to/harness
```

Then open `/path/to/harness/index.html` from disk, or serve the folder with `python -m http.server`. The hash picks the scenario, theme and replay speed, and the controls at the top change them: `#scenario=answer&theme=dark&speed=0.3`. `speed=0` replays instantly; `wide=1` starts with the panel expanded; `expand=<ms>` opens the first trace after that long.

Scenarios (in `tests/harness/scenarios.js`): `empty`, `drawer-closed`, `not-configured`, `waiting`, `working`, `answer`, `streaming-table`, `scrolled`, `stopped`, `error-permission`, `error-model`, `rate-limited`, `rate-limited-minute`, `stock`, `hostile-text`, `internal`, `hourly-limit`, `too-long`, `session-full`, `session-closed`, `recovery`, and for the write path `docket`, `docket-quotation`, `receipt`, `receipt-refused`, `discarded`, `draft-discarded`, `docket-expired`, `docket-stale`, `docket-stale-live`, `docket-lines`, `docket-superseded`, `docket-gone`, `docket-lost`. Each types its question, sends it, and replays the server's response and events with their recorded timing. `hostile-text` puts raw HTML in every field the server or model fills; nothing in it should render as markup or run. The harness runs the real bundle, so answers pass through the renderer and then DOMPurify exactly as in Desk.

Screenshots of scenarios in both themes at 1440, 1024 and 390 pixels wide, through a headless Edge or Chrome:

```sh
node tests/harness/shoot.mjs /path/to/harness /path/to/shots answer stock:expand=3000
```

`SHOT_WIDTHS`, `SHOT_THEMES` and `SHOT_WAIT_MS` narrow or lengthen a run.

## Unit tests

The panel's logic lives in plain modules under `foreman/public/js/foreman/` (`turns.js`, `client.js`, `activity.js`, `markdown.js`, `routes.js`) with no Frappe or browser dependency; `client.js` takes its server calls, storage and clock as arguments, so its tests use stubs. The tests run on Node 24 and in CI, with no `npm install`: DOMPurify (`sanitise.js`) needs a browser and is exercised in the harness, while the tests check the renderer's output against the same allowlist, including a fuzz test and timing tests that keep rendering linear:

```sh
node --test "tests/js/*.test.mjs"
```
