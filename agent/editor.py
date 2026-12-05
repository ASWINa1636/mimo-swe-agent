
class CodeEditor:

    def __init__(self, sandbox, is_candidate):
        self.sandbox = sandbox
        self.is_candidate = is_candidate

    def apply(self, edits, blocks):

        if not isinstance(edits, list) or not edits:
            raise ValueError("No valid edits generated")

        block_map = {
            block["block_id"]: block
            for block in blocks
        }

        originals = {}
        changes = {}

        for edit in edits:

            if not isinstance(edit, dict):
                raise ValueError("Invalid edit object")

            block_id = edit.get("block_id")
            path = edit.get("file")
            if not path and not block_id:
                raise ValueError(
                    "Every edit must include an exact file path "
                    "or a valid block_id. "
                    "Line numbers alone are insufficient."
                )
            
            start = edit.get("start_line")
            end = edit.get("end_line", start)

            if type(start) is not int or type(end) is not int:
                raise ValueError("Invalid line numbers")

            block = (
                block_map.get(block_id)
                if isinstance(block_id, str)
                else None
            )

            # Recover file path from a malformed block ID.
            if not path and isinstance(block_id, str):
                path = block_id.rsplit(":", 1)[0]

            if block is None:
                matches = [
                    candidate
                    for candidate in blocks
                    if candidate["file"] == path
                    and candidate["start_line"] <= start
                    and start <= end
                    and end <= candidate["end_line"]
                ]

                if len(matches) != 1:
                    raise ValueError(
                        f"No unique visible source block "
                        f"for {path}:{start}-{end}"
                    )

                block = matches[0]
                block_id = block["block_id"]

                print("[Editor] Resolved block:", block_id)

            if path and path != block["file"]:
                raise ValueError("File and block mismatch")

            path = block["file"]

            if not self.is_candidate(path):
                raise ValueError(f"Protected file: {path}")

            if path not in originals:
                originals[path] = self.sandbox.read_file(path)

            lines = originals[path].splitlines(keepends=True)

            lower = block["start_line"]
            upper = block["end_line"]

            actual = "".join(lines[lower - 1:upper])

            if actual != block["code"]:
                raise ValueError(f"Stale source block: {block_id}")

            operation = edit.get("operation")
            start = edit.get("start_line")
            end = edit.get("end_line", start)
            replacement = edit.get("replacement", "")

            if type(start) is not int or type(end) is not int:
                raise ValueError("Line numbers must be integers")

            if not isinstance(replacement, str):
                raise ValueError("Invalid replacement")

            forbidden = (
                "[OMITTED SOURCE;",
                "omitted for brevity",
                "existing implementation omitted",
                "placeholder to keep compilation",
                "rest of the code remains unchanged"
            )

            if any(
                marker.lower() in replacement.lower()
                for marker in forbidden
            ):
                raise ValueError("Placeholder code detected")

            if not lower <= start <= upper:
                raise ValueError("Start line outside source block")

            if operation == "insert_before":

                if end != start:
                    raise ValueError("Invalid insertion range")

                left = right = start - 1

            elif operation == "insert_after":

                if end != start:
                    raise ValueError("Invalid insertion range")

                left = right = start

            elif operation in {"replace", "delete"}:

                if not start <= end <= upper:
                    raise ValueError("Invalid edit range")

                left = start - 1
                right = end

                if operation == "delete":
                    replacement = ""

            else:
                raise ValueError(
                    f"Unsupported operation: {operation}"
                )

            # Preserve the original line-ending convention.
            newline = "\r\n" if "\r\n" in originals[path] else "\n"

            replacement = replacement.replace("\r\n", "\n")
            replacement = replacement.replace("\n", newline)

            if replacement and not replacement.endswith(newline):
                replacement += newline

            old_text = "".join(lines[left:right])

            # Ignore harmless no-op edits.
            if old_text == replacement:
                continue

            changes.setdefault(path, []).append(
                (left, right, replacement)
            )

        updated = {}

        for path, edits_for_file in changes.items():

            edits_for_file.sort(
                key=lambda item: (item[0], item[1])
            )

            previous = None

            for current in edits_for_file:

                if previous is not None:

                    if (
                        current[0] < previous[1]
                        or current[0] == previous[0]
                    ):
                        raise ValueError(
                            f"Overlapping edits in {path}"
                        )

                previous = current

            lines = originals[path].splitlines(keepends=True)

            # Apply from bottom to top to preserve line numbers.
            for start, end, replacement in reversed(edits_for_file):

                if (
                    start == end
                    and start > 0
                    and not lines[start - 1].endswith(("\n", "\r"))
                    and replacement
                ):
                    lines[start - 1] += (
                        "\r\n" if "\r\n" in originals[path] else "\n"
                    )

                lines[start:end] = replacement.splitlines(
                    keepends=True
                )

            content = "".join(lines)

            if content != originals[path]:
                updated[path] = content

        if not updated:
            raise RuntimeError("No source changes")

        # Write only after validating all edits.
        written = []

        try:

            for path, content in updated.items():

                if self.sandbox.read_file(path) != originals[path]:
                    raise RuntimeError(f"Source changed: {path}")

                written.append(path)

                self.sandbox.write_file(path, content)

                print("[Editor] Modified:", path)

        except Exception as error:

            rollback_errors = []

            for path in reversed(written):

                try:
                    self.sandbox.write_file(
                        path,
                        originals[path]
                    )

                except Exception as rollback_error:
                    rollback_errors.append(
                        f"{path}: {rollback_error}"
                    )

            if rollback_errors:
                raise RuntimeError(
                    "Rollback failed: "
                    + "; ".join(rollback_errors)
                ) from error

            raise

        return list(updated)
