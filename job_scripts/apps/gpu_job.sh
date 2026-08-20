#!/bin/bash
#SBATCH -J gpu_demo
#SBATCH -p gpu
#SBATCH -N 1
#SBATCH -n 1
#SBATCH -c 8
#SBATCH --gres=gpu:1
#SBATCH -o logs/%x-%j.out
#SBATCH -e logs/%x-%j.err

set -euo pipefail
mkdir -p logs

echo "CUDA devices: ${CUDA_VISIBLE_DEVICES:-unset}"

# module purge
# module load cuda
# source activate myenv

python train_gpu.py
