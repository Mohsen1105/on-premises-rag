#!/usr/bin/env python3
"""
Test script for LLM mode with Cypher generation
"""
import requests
import json

API_URL = "http://localhost:8002/query"

def test_llm_mode(question):
    """Test LLM mode with Cypher generation"""
    print(f"\n{'='*80}")
    print(f"Question: {question}")
    print(f"{'='*80}")

    payload = {
        "question": question,
        "answer_mode": "llm",
        "limit": 10
    }

    try:
        response = requests.post(API_URL, json=payload, timeout=180)
        response.raise_for_status()

        result = response.json()

        print(f"\nAnswer Mode Used: {result.get('answer_mode_used', 'N/A')}")
        print(f"Status: {result.get('status', 'N/A')}")
        print(f"Context Count: {result.get('context_count', 0)}")
        print(f"\nAnswer:\n{result.get('answer', 'No answer')}")

        if result.get('sources'):
            print(f"\nSources ({len(result['sources'])} results):")
            for i, source in enumerate(result['sources'][:3], 1):
                print(f"\n{i}. {json.dumps(source, indent=2, ensure_ascii=False)[:200]}...")

        return result

    except requests.Timeout:
        print(f"[ERROR] Request timed out after 180 seconds")
    except requests.RequestException as e:
        print(f"[ERROR] Request failed: {e}")
    except Exception as e:
        print(f"[ERROR] Unexpected error: {e}")

    return None


def test_simple_mode(question):
    """Test Simple mode for comparison"""
    print(f"\n{'='*80}")
    print(f"Question (Simple Mode): {question}")
    print(f"{'='*80}")

    payload = {
        "question": question,
        "answer_mode": "simple",
        "limit": 10
    }

    try:
        response = requests.post(API_URL, json=payload, timeout=60)
        response.raise_for_status()

        result = response.json()

        print(f"\nAnswer Mode Used: {result.get('answer_mode_used', 'N/A')}")
        print(f"Status: {result.get('status', 'N/A')}")
        print(f"Context Count: {result.get('context_count', 0)}")
        print(f"\nAnswer:\n{result.get('answer', 'No answer')[:500]}...")

        return result

    except Exception as e:
        print(f"[ERROR] {e}")

    return None


if __name__ == "__main__":
    # Test questions
    questions = [
        "Which wells had stuck pipe problems?",
        "Show me all wells drilled in area PZ",
        "What mud types were used in well GS-296WO1?"
    ]

    print("\n" + "="*80)
    print("Testing LLM Mode with Cypher Generation")
    print("="*80)

    for question in questions:
        test_llm_mode(question)
        print("\n" + "-"*80)

    print("\n\n" + "="*80)
    print("Testing Simple Mode for Comparison")
    print("="*80)

    test_simple_mode(questions[0])
