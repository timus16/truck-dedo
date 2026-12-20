#!/usr/bin/env bash
set -e
rasa run actions --port 5055 &
exec rasa run --enable-api --cors "*" --port 5005