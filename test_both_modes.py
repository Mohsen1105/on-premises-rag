#!/usr/bin/env python3
"""
Test both Simple and LLM modes
"""
import os
import requests
import json

API_URL = f"http://localhost:{os.getenv('API_PORT', '8002')}/query"

def test_query(question, mode):
    """Test a query in specified mode"""
    print(f"\n{'='*80}")
    print(f"Mode: {mode.upper()}")
    print(f"Question: {question}")
    print(f"{'='*80}")

    payload = {
        "question": question,
        "answer_mode": mode,
        "limit": 10
    }

    try:
        response = requests.post(API_URL, json=payload, timeout=120)
        response.raise_for_status()
        result = response.json()

        print(f"\n[OK] Answer Mode: {result.get('answer_mode_used')}")
        print(f"[OK] Status: {result.get('status')}")
        print(f"[OK] Context Count: {result.get('context_count')}")
        print(f"\nAnswer:\n{result.get('answer')[:300]}...")

        if result.get('sources'):
            print(f"\nFirst source:")
            print(json.dumps(result['sources'][0], indent=2, ensure_ascii=False)[:300])

        return True

    except Exception as e:
        print(f"\n[ERROR] {e}")
        return False


if __name__ == "__main__":
    test_cases = [
        ("Show daily reports for well BH-051", "llm"),
        ("Show daily reports for well BH-051", "simple"),
        ("Which wells had stuck pipe problems?", "llm"),
        ("Which wells had stuck pipe problems?", "simple"),
    ]

    print("\n" + "="*80)
    print("Testing Both Answer Modes")
    print("="*80)

    results = []
    for question, mode in test_cases:
        success = test_query(question, mode)
        results.append((question, mode, success))
        print("\n" + "-"*80)

    print("\n\n" + "="*80)
    print("Test Summary")
    print("="*80)
    for question, mode, success in results:
        status = "[PASS]" if success else "[FAIL]"
        print(f"{status} - {mode.upper()}: {question[:50]}...")
