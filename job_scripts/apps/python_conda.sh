#!/bin/bash
#SBATCH -J python_conda
#SBATCH -p normal
#SBATCH -N 1
#SBATCH -n 1
#SBATCH -c 8
#SBATCH -o logs/%x-%j.out
#SBATCH -e logs/%x-%j.err

set -euo pipefail
mkdir -p logs

# Adjust these lines to match the cluster modules and your environment.
# module purge
# module load anaconda
# source activate myenv

python train.py --config config.yaml
