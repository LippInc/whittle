# deployment profile for the billing job
SERVICE_NAME=ledger
REGION=eu-west-1
OUT_DIR=$BASE_DIR/out
CACHE_DIR=/var/cache/ledger
LOG_DIR=$LOG_ROOT/logs
QUEUE=default
WORKERS=4
