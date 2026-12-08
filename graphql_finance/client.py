"""Minimal GraphQL-over-HTTP client.

A GraphQL request is just a POST with `query` and `variables`, so no GraphQL
library is needed. What does need care is error handling: a bad query usually
comes back as HTTP 200 with an `errors` list, so the status code alone says
nothing about success.
"""

from __future__ import annotations

import logging
from pathlib import Path

import requests
from tenacity import Retrying, before_sleep_log, retry_if_exception_type, stop_after_attempt, wait_exponential_jitter

logger = logging.getLogger("graphql_finance")

QUERY_DIR = Path(__file__).parent / "queries"


class GraphQLError(Exception):
    """The request failed for a reason that retrying will not fix."""


class TransientError(GraphQLError):
    """Rate limit, server error or network failure: worth retrying."""


def load_query(name: str) -> str:
    return (QUERY_DIR / f"{name}.graphql").read_text()


class GraphQLClient:
    def __init__(
        self,
        url: str,
        token: str | None = None,
        timeout: float = 30,
        max_attempts: int = 4,
        initial_wait: float = 1,
        session: requests.Session | None = None,
    ):
        self.url = url
        self.timeout = timeout
        self.max_attempts = max_attempts
        self.initial_wait = initial_wait
        self.session = session or requests.Session()
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}

    def execute(self, query: str, variables: dict | None = None) -> dict:
        """Run a query and return its `data` object."""
        retrying = Retrying(
            retry=retry_if_exception_type(TransientError),
            wait=wait_exponential_jitter(initial=self.initial_wait, max=15),
            stop=stop_after_attempt(self.max_attempts),
            before_sleep=before_sleep_log(logger, logging.WARNING),
            reraise=True,
        )
        return retrying(self._post, query, variables or {})

    def _post(self, query: str, variables: dict) -> dict:
        try:
            resp = self.session.post(
                self.url,
                json={"query": query, "variables": variables},
                headers=self.headers,
                timeout=self.timeout,
            )
        except (requests.ConnectionError, requests.Timeout) as exc:
            raise TransientError(f"{self.url}: {exc}") from exc

        if resp.status_code == 429 or resp.status_code >= 500:
            raise TransientError(f"{self.url}: HTTP {resp.status_code}")
        if resp.status_code in (401, 403):
            raise GraphQLError(f"{self.url}: HTTP {resp.status_code}, missing, invalid or expired token")

        try:
            body = resp.json()
        except ValueError as exc:
            raise GraphQLError(f"{self.url}: HTTP {resp.status_code}, non-JSON response: {resp.text[:200]}") from exc

        # Partial data alongside `errors` is treated as failure: a chart built
        # from half a response would look complete.
        if body.get("errors"):
            messages = "; ".join(e.get("message", str(e)) for e in body["errors"])
            raise GraphQLError(f"{self.url}: {messages}")
        if not resp.ok or body.get("data") is None:
            raise GraphQLError(f"{self.url}: HTTP {resp.status_code}, no data in response")
        return body["data"]
