import os
import django
from django.conf import settings

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'your_project.settings')
django.setup()

from notification.utils.service import notification_service

def test_firebase_connection():
    """Test Firebase connection"""
    try:
        # Try to initialize Firebase
        notification_service._init_firebase()
        print("✅ Firebase initialized successfully!")
        return True
    except Exception as e:
        print(f"❌ Firebase initialization failed: {e}")
        return False

def test_notification_creation():
    """Test notification creation"""
    try:
        from notification.models import Notification
        from authentication.models import HRMUser
        
        # Get a test user
        user = HRMUser.objects.first()
        if not user:
            print("❌ No users found. Create a user first.")
            return False
        
        # Create test notification
        notification = notification_service.create_notification(
            title="Firebase Test",
            description="This is a test notification to verify Firebase setup.",
            notification_type="info",
            created_by=user
        )
        
        print(f"✅ Test notification created: {notification.id}")
        return True
        
    except Exception as e:
        print(f"❌ Notification creation failed: {e}")
        return False

if __name__ == "__main__":
    print("Testing Firebase Setup...")
    print("-" * 50)
    
    # Test Firebase connection
    firebase_ok = test_firebase_connection()
    
    # Test notification creation
    if firebase_ok:
        notification_ok = test_notification_creation()
        
        if notification_ok:
            print("\n🎉 All tests passed! Firebase is ready to use.")
        else:
            print("\n⚠️ Firebase connected but notification creation failed.")
    else:
        print("\n❌ Firebase connection failed. Check your configuration.")