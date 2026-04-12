from django.conf import settings

def get_cookie_settings():
    return settings.JWT_COOKIE

def set_jwt_cookies(response, access_token, refresh_token):
    cfg = get_cookie_settings()
    
    response.set_cookie(
        key=cfg['ACCESS_TOKEN_NAME'],
        value=access_token,
        httponly=cfg['HTTPONLY'],
        secure=cfg['SECURE'],
        samesite=cfg['SAMESITE'],
        max_age=cfg['ACCESS_MAX_AGE'],
    )
    response.set_cookie(
        key=cfg['REFRESH_TOKEN_NAME'],
        value=refresh_token,
        httponly=cfg['HTTPONLY'],
        secure=cfg['SECURE'],
        samesite=cfg['SAMESITE'],
        max_age=cfg['REFRESH_MAX_AGE'],
    )
    return response

def delete_jwt_cookies(response):
    cfg = get_cookie_settings()
    response.delete_cookie(cfg['ACCESS_TOKEN_NAME'])
    response.delete_cookie(cfg['REFRESH_TOKEN_NAME'])
    return response