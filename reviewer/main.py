"""
Entrypoint run by the GitHub Actions workflow.

  1. Fetch the PR diff via the GitHub API
  2. Run the LangGraph agent on it
  3. Either print the results (dry run) or post them as PR comments

Controlled by the POST_COMMENTS env var, so you can validate accuracy
silently before it starts leaving live comments on real PRs.
"""

import json
import os
import sys

from reviewer.agent import review_diff
from reviewer.github_client import from_env


def main() -> int:
    diff = os.environ.get("DIFF_OVERRIDE")  # lets you test locally with a file
    client = None

    if diff is None:
        client = from_env()
        diff = client.get_pr_diff()

    if not diff.strip():
        print("Empty diff — nothing to review.")
        return 0

    issues = review_diff(diff)

    print(f"Found {len(issues)} issue(s):")
    print(json.dumps(issues, indent=2))

    post = os.environ.get("POST_COMMENTS", "false").lower() == "true"
    if post:
        if client is None:
            client = from_env()
        client.post_review_comments(issues)
        print("Posted review comments to the PR.")
    else:
        print("POST_COMMENTS is false — dry run only, nothing posted.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
