#!/bin/sh
# Render the Alertmanager config template.
#
# prom/alertmanager ships no `envsubst` (only busybox sh/sed), so the ${VAR}
# placeholders in ../alertmanager.yml are substituted with sed here. Values are
# supplied through the container environment (see the `alertmanager` service in
# docker-compose.yml). Defaults match the previous envsubst invocation.
set -eu

tpl=/etc/alertmanager/alertmanager.yml.tmpl
out=/tmp/alertmanager.yml

sed \
  -e "s|\${SLACK_WEBHOOK_URL}|${SLACK_WEBHOOK_URL:-https://hooks.slack.com/services/placeholder}|g" \
  -e "s|\${SLACK_CHANNEL}|${SLACK_CHANNEL:-#test-drift}|g" \
  -e "s|\${PAGERDUTY_SERVICE_KEY}|${PAGERDUTY_SERVICE_KEY:-unconfigured}|g" \
  -e "s|\${JIRA_WEBHOOK_URL}|${JIRA_WEBHOOK_URL:-http://localhost:9/jira-unconfigured}|g" \
  "$tpl" > "$out"

exec alertmanager --config.file="$out" --storage.path=/alertmanager
