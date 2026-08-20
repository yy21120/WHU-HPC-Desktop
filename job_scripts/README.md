# WHU HPC 作业脚本模板

这些脚本按 Slurm 作业系统编写，可通过桌面端软件上传后执行 `sbatch script.sh` 提交。

使用建议：

1. 在 Windows 上编辑脚本时保存为 UTF-8 无 BOM。
2. 换行符使用 LF，避免 CRLF 导致脚本在 Linux 上执行失败。
3. 按实际分区修改 `#SBATCH -p normal` 或 `#SBATCH -p gpu`。
4. 按实际软件环境修改 `module load`、`source activate`、可执行程序路径和输入文件路径。
5. 提交后使用 `squeue -u 用户名` 查看排队和运行状态，使用 `sacct` 查看近期完成和失败记录。
6. Matlab 等依赖当前目录的任务，请确认 `#SBATCH -D` 指向脚本和 `.m` 文件所在目录，例如 `/scratch/your_username`。

目录说明：

- `basic/cpu_serial.sh`：单节点 CPU 串行或多线程 Python/程序作业。
- `basic/mpi_multi_node.sh`：多节点 MPI 作业。
- `basic/job_array.sh`：批量参数扫描或批处理任务数组。
- `apps/python_conda.sh`：Conda/Python 作业模板。
- `apps/gpu_job.sh`：GPU 作业模板。
- `apps/openmp_job.sh`：OpenMP 多线程作业模板。
- `apps/matlab_job.sh`：Matlab 批处理作业模板，失败时会把异常写入日志。
- `helpers/check_jobs.sh`：查询当前和近三天作业记录。
- `helpers/submit_all_sh_in_dir.sh`：批量提交一个目录下的 `.sh` 作业脚本。
- `helpers/cancel_job.sh`：取消指定作业。
