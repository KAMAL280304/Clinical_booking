import asyncio
from motor.motor_asyncio import AsyncIOMotorClient
from app.core.config import settings

async def seed():
    print("Connecting to MongoDB Atlas...")
    client = AsyncIOMotorClient(
        settings.MONGO_URI,
        serverSelectionTimeoutMS=5000,
        tls=True,
        tlsAllowInvalidCertificates=True
    )
    db = client[settings.MONGO_DB_NAME]
    
    # 1. Insert a Test Clinic
    clinic_doc = {
        "clinic_id": "CLINIC01",
        "name": "Chennai General Hospital",
        "location": "T. Nagar, Chennai",
        "start_time": "09:00",
        "avg_consult_time": 5
    }
    await db["clinics"].update_one(
        {"clinic_id": "CLINIC01"},
        {"$set": clinic_doc},
        upsert=True
    )
    print("✅ Seeded Clinic: Chennai General Hospital")
    
    # 2. Insert a Test Doctor
    doctor_doc = {
        "doctor_id": "DR001",
        "name": "Dr. Kamal Raj",
        "clinic_id": "CLINIC01",
        "specialization": "General Physician",
        "avg_consult_time": 5,
        "is_active": True
    }
    await db["doctors"].update_one(
        {"doctor_id": "DR001"},
        {"$set": doctor_doc},
        upsert=True
    )
    print("✅ Seeded Doctor: Dr. Kamal Raj")
    
    print("\nDatabase is now seeded! Your WhatsApp flow will show Dr. Kamal Raj, and your Nurse Dashboard will fetch DR001 successfully.")

if __name__ == "__main__":
    asyncio.run(seed())
