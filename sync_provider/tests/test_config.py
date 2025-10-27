"""
Configuration Test Script
Run this in both HRM and ERP projects
"""
import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'your_project.settings')
django.setup()

from django.conf import settings

def test_configuration():
    print("=" * 60)
    print("🔧 CONFIGURATION TEST")
    print("=" * 60)
    
    # Test 1: Required settings exist
    required_settings = [
        'SERVICE_NAME',
        'SERVICE_AUTH_SECRET',
        'ALLOWED_SERVICES',
    ]
    
    print("\n1️⃣  Checking Required Settings...")
    for setting in required_settings:
        value = getattr(settings, setting, None)
        if value:
            # Mask secret for security
            if 'SECRET' in setting:
                display_value = value[:10] + "..." if len(value) > 10 else "***"
            else:
                display_value = value
            print(f"   ✅ {setting}: {display_value}")
        else:
            print(f"   ❌ {setting}: NOT CONFIGURED")
            return False
    
    # Test 2: Service-specific settings
    service_name = settings.SERVICE_NAME
    print(f"\n2️⃣  Service-Specific Settings (Current: {service_name})...")
    
    if service_name == 'hrm':
        if hasattr(settings, 'ERP_WEBHOOK_URL'):
            print(f"   ✅ ERP_WEBHOOK_URL: {settings.ERP_WEBHOOK_URL}")
        else:
            print("   ❌ ERP_WEBHOOK_URL: NOT CONFIGURED")
            return False
    
    elif service_name == 'erp':
        if hasattr(settings, 'HRM_API_BASE_URL'):
            print(f"   ✅ HRM_API_BASE_URL: {settings.HRM_API_BASE_URL}")
        else:
            print("   ❌ HRM_API_BASE_URL: NOT CONFIGURED")
            return False
    
    # Test 3: Secret key strength
    print("\n3️⃣  Checking Security...")
    secret_length = len(settings.SERVICE_AUTH_SECRET)
    if secret_length >= 64:
        print(f"   ✅ SERVICE_AUTH_SECRET length: {secret_length} chars (Strong)")
    elif secret_length >= 32:
        print(f"   ⚠️  SERVICE_AUTH_SECRET length: {secret_length} chars (Acceptable)")
    else:
        print(f"   ❌ SERVICE_AUTH_SECRET length: {secret_length} chars (Too weak!)")
        return False
    
    # Test 4: Service whitelist
    print("\n4️⃣  Checking Service Whitelist...")
    allowed = settings.ALLOWED_SERVICES
    print(f"   ✅ Allowed Services: {allowed}")
    
    print("\n" + "=" * 60)
    print("✅ ALL CONFIGURATION TESTS PASSED!")
    print("=" * 60)
    return True

if __name__ == '__main__':
    try:
        test_configuration()
    except Exception as e:
        print(f"\n❌ Configuration test failed: {str(e)}")