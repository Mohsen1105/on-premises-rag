# test_rag.py
import json
import os

import requests

API_PORT = os.getenv("API_PORT", "8002")
API_BASE = f"http://localhost:{API_PORT}"

try:
    health = requests.get(f"{API_BASE}/health", timeout=5)
    print(f"API Health: {health.json()}")
except Exception:
    print("ERROR: API is not running. Start it with: start.bat or uvicorn graph_rag.api:app --port 8002")
    raise SystemExit(1)

queries = [
    {"question": "What drilling problems occurred with stuck pipe?", "limit": 10},
    {"question": "What was the mud weight when drilling at depths over 2000m?", "limit": 10},
    {"question": "Which wells had issues with mud losses?", "limit": 15},
]

for query in queries:
    print("\n" + "=" * 80)
    print(f"Question: {query['question']}")
    print("-" * 80)

    try:
        response = requests.post(f"{API_BASE}/query", json=query, timeout=120)

        if response.status_code == 200:
            data = response.json()
            print(f"Response keys: {data.keys()}")

            if "answer" in data:
                print(f"Answer: {data['answer'][:500]}...")
                print(f"Sources found: {len(data.get('sources', []))}")
                print(f"Context count: {data.get('context_count', 0)}")

                if data.get("sources"):
                    print("\nTop sources:")
                    for source in data["sources"][:3]:
                        print(f"  - {source['wellcode']} ({source['date']}): Score {source['score']:.3f}")
            else:
                print(f"Unexpected response format: {json.dumps(data, indent=2)}")
        else:
            print(f"Error: HTTP {response.status_code}")
            print(f"Response: {response.text}")

    except Exception as e:
        print(f"Error: {e}")
