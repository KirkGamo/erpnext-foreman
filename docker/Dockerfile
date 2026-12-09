# ERPNext with the foreman app baked in. Build context: the repository root.
FROM frappe/erpnext:v16.63.0

ARG BENCH=/home/frappe/frappe-bench
WORKDIR ${BENCH}

# Dependencies first, in their own layer: editing app code then rebuilds without the network.
# The build backend is installed here too so the editable install below needs no download.
COPY --chown=frappe:0 pyproject.toml package*.json yarn.lock* apps/foreman/
RUN uv pip install --quiet --no-cache --python env/bin/python -r apps/foreman/pyproject.toml "flit_core>=3.4,<4" \
	&& uv pip check --quiet --python env/bin/python \
	&& if [ -f apps/foreman/package.json ]; then \
		cd apps/foreman \
		&& yarn install --frozen-lockfile --non-interactive --cache-folder /tmp/yarn-cache \
		&& rm -rf /tmp/yarn-cache; \
	fi

COPY --chown=frappe:0 . apps/foreman/

# Install the app editable into the bench virtualenv (as `bench get-app` does), list it for
# the bench, then build its assets. `bench build` writes to sites/assets, but this image keeps
# built assets in ${BENCH}/assets and the entrypoint links sites/assets to it at start-up, so
# link it for the build and remove the link afterwards. esbuild merges into the existing
# assets.json, so the frappe and erpnext entries stay.
# Files copied from a Windows checkout arrive executable; give them the modes the base image uses.
RUN chmod -R u=rwX,g=rwX,o=rX apps/foreman \
	&& find apps/foreman -type f -exec chmod a-x {} + \
	&& uv pip install --quiet --no-cache --offline --no-deps --no-build-isolation -e apps/foreman --python env/bin/python \
	&& ls -1 apps > sites/apps.txt \
	&& ln -s ${BENCH}/assets sites/assets \
	&& bench build --app foreman \
	&& rm sites/assets \
	&& test -e assets/foreman \
	&& jq -e 'has("desk.bundle.js") and has("erpnext.bundle.js")' assets/assets.json > /dev/null \
	&& find apps/foreman -name __pycache__ -type d -prune -exec rm -rf {} +
