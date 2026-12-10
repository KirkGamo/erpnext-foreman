"""Loaders for Dynamics 365 Finance and Operations data-entity exports (CSV).

Everything except `writer` is plain Python with no Frappe imports, so the parsing and mapping rules
are unit-tested without a site. `writer` checks the records against a site and writes them.
"""
