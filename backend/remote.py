import json
import subprocess


class RemoteUnavailable(Exception):
    pass


class SshTransport:
    def __init__(self, settings):
        self.command = [
            "ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o",
            "UpdateHostKeys=no", "-o", "ConnectTimeout=7", settings.ssh_host,
            "python3", "-B", settings.worker_path,
        ] if settings.ssh_host and settings.worker_path else None

    def request(self, payload):
        if self.command is None:
            raise RemoteUnavailable("请在 .env 配置模型服务器及 Worker 路径")
        try:
            response = subprocess.run(
                self.command, input=json.dumps(payload).encode("ascii"), capture_output=True,
                timeout=15, check=True,
            )
            return json.loads(response.stdout.decode("utf-8"))
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            raise RemoteUnavailable("远程任务暂时无法连接") from error

    def submit(self, job_id, model, case_id, cutoff, threshold_dbz):
        return self.request({
            "operation": "submit", "job_id": job_id, "model": model,
            "case_id": case_id, "cutoff": cutoff, "threshold_dbz": threshold_dbz,
        })

    def status(self, job_id):
        return self.request({"operation": "status", "job_id": job_id})
