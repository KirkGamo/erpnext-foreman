#!/usr/bin/env bash
# Builds the panel bundles in a throwaway container from the project image and assembles the
# harness: the built panel, Desk's own stylesheet and font, and the harness page and scripts.
# The Compose stack is not touched.
#
#   tests/harness/build.sh [output folder]      default: $TMPDIR/foreman-harness
#   python -m http.server 8765 --directory <output folder>
#   open http://localhost:8765/
#
# Needs Docker and the image `foreman-erpnext:dev` (built by the stack); nothing is pulled.

set -euo pipefail

IMAGE="${FOREMAN_IMAGE:-foreman-erpnext:dev}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="${1:-${TMPDIR:-/tmp}/foreman-harness}"
BENCH=/home/frappe/frappe-bench

# Docker Desktop on Windows wants C:/… paths; Git Bash gives /c/….
host_path() {
	if command -v cygpath > /dev/null; then cygpath -m "$1"; else printf '%s' "$1"; fi
}

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
mkdir -p "$OUT"

# A copy of the working tree, so the build sees uncommitted changes and writes nothing here.
tar -C "$ROOT" --exclude=.git --exclude=node_modules --exclude=.venv -cf - . | tar -C "$STAGE" -xf -

MSYS_NO_PATHCONV=1 docker run --rm --entrypoint bash \
	-v "$(host_path "$STAGE"):$BENCH/apps/foreman" \
	-v "$(host_path "$OUT"):/out" \
	"$IMAGE" -c "
		set -e
		cd $BENCH/apps/foreman
		# The app's browser dependencies (DOMPurify), as the image build installs them.
		if [ -f package.json ]; then
			yarn install --frozen-lockfile --non-interactive --cache-folder /tmp/yarn-cache > /tmp/yarn.log 2>&1 || { cat /tmp/yarn.log; exit 1; }
		fi
		cd $BENCH
		ln -s $BENCH/assets sites/assets
		bench build --app foreman > /tmp/build.log 2>&1 || { cat /tmp/build.log; exit 1; }
		rm -rf /out/assets
		mkdir -p /out/assets/foreman /out/assets/frappe/dist/css /out/assets/frappe/css/fonts/inter
		cp assets/foreman/dist/js/foreman_panel.bundle.*.js /out/assets/foreman/
		cp assets/foreman/dist/css/foreman.bundle.*.css /out/assets/foreman/
		cp assets/frappe/dist/css/desk.bundle.*.css /out/assets/frappe/dist/css/
		cp assets/frappe/css/fonts/inter/InterVariable*.woff2 /out/assets/frappe/css/fonts/inter/
		rm -f /out/assets/*/*.map /out/assets/frappe/dist/css/*.map
		for f in /out/assets/foreman/*; do echo \"\$(basename \$f): \$(wc -c < \$f) bytes, \$(gzip -c \$f | wc -c) gzipped\"; done
		# Relative font paths, so the page also works opened straight from disk.
		sed -i 's|url(/assets/frappe/css/fonts/|url(../../css/fonts/|g' /out/assets/frappe/dist/css/desk.bundle.*.css
		cd /out
		{
			echo 'window.HARNESS_ASSETS = {'
			echo \"  panel_js: '\$(ls assets/foreman/foreman_panel.bundle.*.js)',\"
			echo \"  panel_css: '\$(ls assets/foreman/foreman.bundle.*.css)',\"
			echo \"  desk_css: '\$(ls assets/frappe/dist/css/desk.bundle.*.css)',\"
			echo '};'
		} > manifest.js
	"

cp "$ROOT"/tests/harness/index.html "$ROOT"/tests/harness/stubs.js "$ROOT"/tests/harness/scenarios.js "$OUT"/
echo "Harness ready in $OUT"
