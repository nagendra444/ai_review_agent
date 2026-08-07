"""
Thin wrapper around the GitHub REST API for the two things the reviewer
needs: pulling a PR's diff, and posting comments back onto it.

Kept dependency-free (just `requests`) so it's easy to read and swap out.
"""

import os
import requests


GITHUB_API = "https://api.github.com"


class GitHubClient:
    def __init__(self, token: str, repo: str, pr_number: int):
        """
        repo: "owner/name", e.g. "acme/backend"
        """
        self.repo = repo
        self.pr_number = pr_number
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })

    def get_pr_diff(self) -> str:
        """Fetch the PR diff as raw unified-diff text."""
        url = f"{GITHUB_API}/repos/{self.repo}/pulls/{self.pr_number}"
        headers = {"Accept": "application/vnd.github.v3.diff"}
        resp = self.session.get(url, headers=headers)
        resp.raise_for_status()
        return resp.text

    def get_head_sha(self) -> str:
        """Needed to attach review comments to the correct commit."""
        url = f"{GITHUB_API}/repos/{self.repo}/pulls/{self.pr_number}"
        resp = self.session.get(url)
        resp.raise_for_status()
        return resp.json()["head"]["sha"]

    def post_changes_overview(self, overview: str) -> None:
        """Post a plain 'what this PR changes' comment as its own top-level
        PR comment — independent of the line-by-line review, so it shows
        up even if there are zero issues to flag."""
        if not overview.strip():
            return
        body = f"### What this PR changes\n\n{overview}"
        self._post_summary_comment(body)

    def post_review_comments(self, issues: list[dict], summary: str = "") -> None:
        """
        Post a single PR review: the summary as the top-level review body,
        plus one inline comment per issue.
        `issues` items look like: {"file", "line", "severity", "comment"}
        """
        body = summary or f"AI review found {len(issues)} item(s) to look at."

        if not issues:
            self._post_summary_comment(body or "AI review: no issues found.")
            return

        comments = [
            {
                "path": issue["file"],
                "line": issue["line"],
                "body": f"**[{issue.get('severity', 'note')}]** {issue['comment']}",
            }
            for issue in issues
        ]

        url = f"{GITHUB_API}/repos/{self.repo}/pulls/{self.pr_number}/reviews"
        payload = {
            "commit_id": self.get_head_sha(),
            "event": "COMMENT",  # use "REQUEST_CHANGES" once you trust it more
            "body": body,
            "comments": comments,
        }
        resp = self.session.post(url, json=payload)
        resp.raise_for_status()

    def _post_summary_comment(self, body: str) -> None:
        url = f"{GITHUB_API}/repos/{self.repo}/issues/{self.pr_number}/comments"
        resp = self.session.post(url, json={"body": body})
        resp.raise_for_status()


def from_env() -> GitHubClient:
    """Build a client from the env vars the workflow sets."""
    return GitHubClient(
        token=os.environ["GITHUB_TOKEN"],
        repo=os.environ["REPO"],
        pr_number=int(os.environ["PR_NUMBER"]),
    )
