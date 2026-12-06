
import io
import tarfile
from pathlib import PurePosixPath

import docker


class DockerSandbox:

    def __init__(self, image: str):
        self.client = docker.from_env()
        self.image = image
        self.container = None
        self.repo_path = None

    # --------------------------------------------------
    # CONTAINER MANAGEMENT
    # --------------------------------------------------

    def start(self):
        """Start an isolated Docker container."""

        self.container = self.client.containers.run(
            self.image,
            entrypoint=["sleep"],
            command=["infinity"],
            detach=True,
            network_disabled=True,
            working_dir="/",
            mem_limit="3g",
            nano_cpus=2_000_000_000,
            pids_limit=256,
            cap_drop=["ALL"],
            security_opt=["no-new-privileges"]
        )

        print(
            "Sandbox started:",
            self.container.short_id
        )

        try:
            self.repo_path = self.detect_repository()

            print(
                "[Sandbox] Repository:",
                self.repo_path
            )

        except Exception:
            self.stop()
            raise

    # --------------------------------------------------
    # AUTOMATIC REPOSITORY DETECTION
    # --------------------------------------------------

    def detect_repository(self) -> str:
        """Locate the Git repository inside the container."""

        common_paths = [
            "/testbed",
            "/workspace/repo",
            "/workspace",
            "/app",
            "/repo",
            "/code",
            "/src",
            "/project",
            "/root/repo"
        ]

        # Check common repository locations first.
        for path in common_paths:

            result = self.execute(
                [
                    "git",
                    "-C",
                    path,
                    "rev-parse",
                    "--show-toplevel"
                ],
                workdir="/"
            )

            if result["exit_code"] == 0:
                return result["output"].strip()

        # Search the filesystem if common paths fail.
        print("[Sandbox] Searching for Git repositories...")

        result = self.execute(
            [
                "bash",
                "-c",
                "find / -xdev -name .git "
                "-print -prune 2>/dev/null"
            ],
            workdir="/"
        )

        repositories = []

        for line in result["output"].splitlines():

            path = line.strip()

            if not path.endswith("/.git"):
                continue

            repo = str(PurePosixPath(path).parent)

            check = self.execute(
                [
                    "git",
                    "-C",
                    repo,
                    "rev-parse",
                    "--show-toplevel"
                ],
                workdir="/"
            )

            if check["exit_code"] == 0:
                repositories.append(
                    check["output"].strip()
                )

        repositories = list(dict.fromkeys(repositories))

        if len(repositories) == 1:
            return repositories[0]

        if len(repositories) > 1:
            raise RuntimeError(
                f"Multiple repositories found: {repositories}"
            )

        raise RuntimeError(
            f"No Git repository found in image {self.image}"
        )

    # --------------------------------------------------
    # COMMAND EXECUTION
    # --------------------------------------------------

    def execute(
        self,
        command: list[str],
        workdir: str | None = None
    ) -> dict:

        if self.container is None:
            raise RuntimeError("Sandbox is not running")

        directory = (
            workdir
            or self.repo_path
            or "/"
        )

        result = self.container.exec_run(
            command,
            workdir=directory
        )

        return {
            "exit_code": result.exit_code,
            "output": result.output.decode(
                "utf-8",
                errors="replace"
            )
        }

    # --------------------------------------------------
    # REPOSITORY FILE ACCESS
    # --------------------------------------------------

    def list_files(self) -> list[str]:
        """List tracked repository files."""

        result = self.execute([
            "git",
            "ls-files"
        ])

        if result["exit_code"] != 0:
            raise RuntimeError(result["output"])

        return result["output"].splitlines()

    def read_file(self, path: str) -> str:
        """Read a tracked file from the working copy."""

        if path not in self.list_files():
            raise ValueError(
                f"Invalid repository file: {path}"
            )

        result = self.execute([
            "cat",
            "--",
            path
        ])

        if result["exit_code"] != 0:
            raise RuntimeError(result["output"])

        return result["output"]

    # --------------------------------------------------
    # FILE MODIFICATION
    # --------------------------------------------------

    def write_file(self, path: str, content: str):

        if path not in self.list_files():
            raise ValueError(
                f"Invalid tracked file: {path}"
            )

        self.upload_file(path, content)

    def upload_file(self, path: str, content: str):

        if self.container is None or not self.repo_path:
            raise RuntimeError("Repository is not available")

        target = PurePosixPath(path)

        if (
            target.is_absolute()
            or ".." in target.parts
            or not target.name
        ):
            raise ValueError("Invalid file path")

        if ".git" in target.parts:
            raise ValueError(
                "Git metadata cannot be modified"
            )

        # Preserve executable bits on tracked regular files, avoiding mode-only diffs.
        mode = 0o644
        result = self.execute(["git", "ls-files", "--stage", "--", path])
        if result["exit_code"] != 0:
            raise RuntimeError("Unable to inspect Git file mode")
        entry = result["output"].splitlines()
        if entry:
            if len(entry) != 1 or entry[0].split()[0] not in {"100644", "100755"}:
                raise ValueError("Only regular tracked files can be overwritten")
            mode = 0o755 if entry[0].startswith("100755 ") else 0o644

        data = content.encode("utf-8")

        buffer = io.BytesIO()

        with tarfile.open(
            fileobj=buffer,
            mode="w"
        ) as archive:

            info = tarfile.TarInfo(
                name=target.name
            )

            info.size = len(data)
            info.mode = mode

            archive.addfile(
                info,
                io.BytesIO(data)
            )

        destination = str(
            PurePosixPath(self.repo_path)
            / target.parent
        )

        success = self.container.put_archive(
            destination,
            buffer.getvalue()
        )

        if not success:
            raise RuntimeError(
                f"Failed to upload {path}"
            )

    # --------------------------------------------------
    # GIT PATCH MANAGEMENT
    # --------------------------------------------------

    def get_diff(self) -> str:
        """Return cumulative changes against HEAD."""

        result = self.execute([
            "git",
            "diff",
            "HEAD"
        ])

        if result["exit_code"] != 0:
            raise RuntimeError(result["output"])

        return result["output"]

    def apply_patch(self, patch: str):
        """Validate and apply a Git patch."""

        if not patch.strip():
            raise ValueError("Patch cannot be empty")

        patch_name = "verification.patch"

        if patch_name in self.list_files():
            raise RuntimeError(
                "Temporary patch filename conflicts "
                "with a tracked file"
            )

        self.upload_file(patch_name, patch)

        try:

            result = self.execute([
                "git",
                "apply",
                "--check",
                patch_name
            ])

            if result["exit_code"] != 0:
                raise RuntimeError(
                    "Patch validation failed:\n"
                    + result["output"]
                )

            result = self.execute([
                "git",
                "apply",
                patch_name
            ])

            if result["exit_code"] != 0:
                raise RuntimeError(
                    "Patch application failed:\n"
                    + result["output"]
                )

        finally:

            self.execute([
                "rm",
                "-f",
                "--",
                patch_name
            ])

    # --------------------------------------------------
    # CLEANUP
    # --------------------------------------------------

    def stop(self):

        if self.container is not None:

            try:
                self.container.remove(force=True)

            finally:
                self.container = None
                self.repo_path = None

            print("Sandbox removed")

    def __enter__(self):
        self.start()
        return self

    def __exit__(
        self,
        exc_type,
        exc_value,
        traceback
    ):
        try:
            self.stop()
        finally:
            self.client.close()
