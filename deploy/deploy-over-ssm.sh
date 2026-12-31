#!/bin/bash
# Run deploy.sh on a server through SSM, and wait for its result.
#
#   TAG=v0.4.0 bash deploy/deploy-over-ssm.sh <instance ID> chat|admin
set -euo pipefail

INSTANCE_ID=${1:?set the GitHub variable with the ID of this server}
SERVER=${2:?chat or admin}
SOURCE="https://raw.githubusercontent.com/$GITHUB_REPOSITORY/${TAG:?}/deploy"

# A release and its rollback fit in this time. After it, SSM stops the script.
RUN_SECONDS=1800
# An offline server may still start the command after this time: SSM adds
# RUN_SECONDS to it.
START_SECONDS=60

PARAMETERS=$(jq -n --arg run "$RUN_SECONDS" --arg source "$SOURCE" --arg tag "$TAG" --arg server "$SERVER" '{
  executionTimeout: [$run],
  commands: [
    "set -e",
    "cd /opt/rag",
    "curl -fsSL \($source)/deploy.sh -o deploy.sh",
    "SOURCE=\($source) sh deploy.sh \($tag) \($server)"
  ]
}')

COMMAND_ID=$(aws ssm send-command \
  --instance-ids "$INSTANCE_ID" \
  --document-name AWS-RunShellScript \
  --comment "deploy $TAG ($SERVER)" \
  --timeout-seconds "$START_SECONDS" \
  --parameters "$PARAMETERS" \
  --query Command.CommandId --output text)

result() {
  aws ssm get-command-invocation --command-id "$COMMAND_ID" --instance-id "$INSTANCE_ID" \
    --query "$1" --output text
}

# Longer than a late start plus a full run, or the next deploy could overlap.
DEADLINE=$((SECONDS + START_SECONDS + 2 * RUN_SECONDS + 60))

while [ "$SECONDS" -lt "$DEADLINE" ]; do
  sleep 10
  STATUS=$(result Status 2>/dev/null || echo Pending)
  echo "$SERVER: $STATUS"

  case "$STATUS" in
    Success)
      exit 0
      ;;
    Failed | Cancelled | TimedOut)
      result '[StandardOutputContent,StandardErrorContent]'
      exit 1
      ;;
  esac
done

echo "::error::No result from the $SERVER server. Check the command in the SSM console before deploying again"
exit 1
