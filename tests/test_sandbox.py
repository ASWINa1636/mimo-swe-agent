
from environment.sandbox import DockerSandbox


images = [
    "format-code-task-001457:latest",
    "format-code-task-001240:latest"
]


for image in images:

    print("\n" + "=" * 50)
    print("Testing:", image)
    print("=" * 50)

    try:

        with DockerSandbox(image) as sandbox:

            print("Repository:", sandbox.repo_path)

            files = sandbox.list_files()

            print("Total tracked files:", len(files))

            print("\nFirst 10 files:")

            for path in files[:10]:
                print("-", path)

            print("\nGit status:")

            result = sandbox.execute([
                "git",
                "status",
                "--short"
            ])

            print(result["output"] or "Clean repository")

            print("SANDBOX TEST PASSED")

    except Exception as e:

        print("SANDBOX TEST FAILED:", e)
