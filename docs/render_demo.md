# Hosted sales demo on Render

Deploy `render.yaml` as a Render Blueprint from a GitHub repository containing this
project's source. The free Python web service runs `python -m tools.hosted_demo`,
binds to Render's PORT, and exposes `/health` for health checks.

The public demo uses sample data only. Each visitor receives an isolated SQLite
database; sessions expire after one hour of inactivity and disappear on process
restart. Contact collection is disabled. Do not add Google or Meta credentials to
this demo service. Do not upload `.env`, `data/`, `.venv/`, or real client config.

Render's free service can sleep while idle; open the link before a presentation.
The public URL will be provided by Render after the first successful deployment.
For production booking records use persistent storage and the live integration,
not this temporary showcase entry point.

Reference: https://render.com/docs/free
