import httpx
import asyncio

async def test_meta_post():
    payload = {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": "123456789",
            "changes": [{
                "value": {
                    "messaging_product": "whatsapp",
                    "metadata": {"display_phone_number": "12345", "phone_number_id": "12345"},
                    "contacts": [{"profile": {"name": "Test User"}, "wa_id": "916369977940"}],
                    "messages": [{
                        "from": "916369977940",
                        "id": "wamid.HBgLOTE",
                        "timestamp": "1665481710",
                        "text": {"body": "Hi"},
                        "type": "text"
                    }]
                },
                "field": "messages"
            }]
        }]
    }
    
    print("Sending fake Meta Webhook payload to local server...")
    async with httpx.AsyncClient() as client:
        try:
            response = await client.post("http://127.0.0.1:8000/webhook", json=payload)
            print(f"Server Response Content: {response.text}")
        except Exception as e:
            print(f"Failed to connect: {e}")

if __name__ == "__main__":
    asyncio.run(test_meta_post())
