#!/bin/bash
set -euo pipefail

USER_NAME="${1:-$USER}"

echo "Running jobs for ${USER_NAME}:"
squeue -u "${USER_NAME}" -o "%.18i %.9P %.40j %.8u %.2t %.10M %.6D %R"

echo
echo "Recent accounting records:"
sacct -u "${USER_NAME}" --format=JobID,JobName,State,Elapsed,ExitCode -S now-3days
