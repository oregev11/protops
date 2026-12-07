"""One read-only SQL statement through the API's SQL console, for scripts that hold no DATABASE_URL:
`PROTOPS_API_URL=http://lab-1:8000 [PROTOPS_API_KEY=…] python scripts/lab/api_sql.py "SELECT count(*) FROM runs"`
prints the first cell of the first row."""

import os
import sys

import httpx


def main(sql: str) -> None:
    key = os.environ.get("PROTOPS_API_KEY")
    response = httpx.post(os.environ["PROTOPS_API_URL"].rstrip("/") + "/api/query", json={"sql": sql}, timeout=30,
                          headers={"Authorization": f"Bearer {key}"} if key else {})
    if not response.is_success:
        sys.exit(f"the API answered {response.status_code}: {response.text[:300]}")
    print(response.json()["rows"][0][0])


if __name__ == "__main__":
    main(sys.argv[1])
