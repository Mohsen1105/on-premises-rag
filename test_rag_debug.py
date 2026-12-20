# test_rag_debug.py
import os
import requests
import json

API_BASE = f"http://localhost:{os.getenv('API_PORT', '8002')}"

query = {
    "question": "What drilling problems occurred with stuck pipe?",
    "limit": 10
}

try:
    response = requests.post(f"{API_BASE}/query", json=query)
    
    print(f"Status Code: {response.status_code}")
    print(f"Response Headers: {response.headers}")
    
    # Try to parse JSON
    try:
        data = response.json()
        print(f"Response JSON: {json.dumps(data, indent=2)}")
    except:
        print(f"Response Text: {response.text}")
        
except requests.exceptions.ConnectionError:
    print("ERROR: Cannot connect to API. Is it running on port 8000?")
except Exception as e:
    print(f"ERROR: {e}")