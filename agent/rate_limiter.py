
import time
from collections import deque

import tiktoken


class RateLimiter:

    def __init__(
        self,
        tpm=8000,
        rpm=30,
        safety_ratio=0.90
    ):
        self.tpm = int(tpm * safety_ratio)
        self.rpm = rpm
        self.window = 60
        self.history = deque()

        self.encoder = tiktoken.get_encoding(
            "o200k_base"
        )

        print(
            f"[RateLimiter] Budget: {self.tpm} TPM | "
            f"{self.rpm} RPM"
        )

    def count_tokens(self, text: str) -> int:
        return len(
            self.encoder.encode(
                text,
                disallowed_special=()
            )
        )

    def prune(self):
        now = time.monotonic()

        while self.history:
            timestamp, _ = self.history[0]

            if now - timestamp < self.window:
                break

            self.history.popleft()

    def used_tokens(self):
        self.prune()

        return sum(
            tokens for _, tokens in self.history
        )

    def acquire(self, estimated_tokens: int):

        if estimated_tokens > self.tpm:
            raise ValueError(
                f"Request requires {estimated_tokens} tokens, "
                f"but safe budget is {self.tpm}. "
                "Reduce source context or output tokens."
            )

        while True:

            self.prune()

            used = self.used_tokens()
            requests = len(self.history)

            if (
                used + estimated_tokens <= self.tpm
                and requests < self.rpm
            ):
                # Reserve the estimated token usage.
                reservation = [
                    time.monotonic(),
                    estimated_tokens
                ]

                self.history.append(reservation)

                print(
                    f"[RateLimiter] Reserved: "
                    f"{estimated_tokens} tokens | "
                    f"Window: {used + estimated_tokens}"
                    f"/{self.tpm}"
                )

                return reservation

            oldest = self.history[0][0]

            wait_time = max(
                1,
                self.window
                - (time.monotonic() - oldest)
                + 1
            )

            print(
                f"[RateLimiter] Budget exhausted. "
                f"Waiting {wait_time:.1f}s..."
            )

            time.sleep(wait_time)

    def record_actual(self, reservation, actual_tokens):
        reservation[1] = actual_tokens

    def get_status(self):
        self.prune()

        used = self.used_tokens()

        return {
            "used_tokens": used,
            "remaining_tokens": max(0, self.tpm - used),
            "requests": len(self.history),
            "token_limit": self.tpm,
            "request_limit": self.rpm
        }
