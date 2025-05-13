# HRM Authentication System Documentation

## Overview

The HRM (Human Resource Management) authentication system provides secure user authentication and authorization for employees. The system is built using Django REST Framework with JWT tokens for stateless authentication.

## Table of Contents

1. [Architecture](#architecture)
2. [Authentication Flow](#authentication-flow)
3. [API Endpoints](#api-endpoints)
4. [Request Examples](#request-examples)
5. [Error Handling](#error-handling)
6. [Security Features](#security-features)
7. [Email Templates](#email-templates)

## Architecture

### Components

- **User Model**: Custom user model (`HRMUser`) linked to employee profiles
- **JWT Authentication**: Using `rest_framework_simplejwt` for token management
- **Email Verification**: 6-digit verification codes with 1-hour expiration
- **Audit Logging**: All authentication actions are logged
- **CRUD Logging**: All database operations are tracked

### Key Models

- `HRMUser`: Custom user model with UUID primary key
- `VerificationCode`: Stores verification/reset codes
- `AuthenticationLog`: Tracks all authentication activities
- `CRUDLog`: Tracks all database operations

## Authentication Flow

### 1. User Signup Flow

```mermaid
sequenceDiagram
    participant C as Client
    participant S as Server
    participant DB as Database
    participant E as Email Service
    
    C->>S: POST /api/auth/signup/ (employee_id, password)
    S->>DB: Check employee exists
    S->>DB: Create user (unverified)
    S->>E: Send verification code
    E-->>C: Email with 6-digit code
    S-->>C: 201 Created (user_id)
    
    C->>S: POST /api/auth/verify-email/ (user_id, code)
    S->>DB: Verify code & mark user verified
    S-->>C: 200 OK (JWT tokens)
```

### 2. Login Flow

```mermaid
sequenceDiagram
    participant C as Client
    participant S as Server
    participant DB as Database
    
    C->>S: POST /api/auth/login/ (identifier, password)
    S->>DB: Find user by email/employee_id
    S->>DB: Check if verified
    S->>DB: Authenticate password
    S-->>C: 200 OK (JWT tokens + user data)
```

### 3. Password Reset Flow

```mermaid
sequenceDiagram
    participant C as Client
    participant S as Server
    participant DB as Database
    participant E as Email Service
    
    C->>S: POST /api/auth/password-reset/request/ (identifier)
    S->>DB: Find user
    S->>E: Send reset code
    E-->>C: Email with 6-digit code
    S-->>C: 200 OK (user_id)
    
    C->>S: POST /api/auth/password-reset/confirm/ (user_id, code, new_password)
    S->>DB: Verify code & update password
    S-->>C: 200 OK
```

## API Endpoints

### 1. Signup
**Endpoint**: `POST /api/auth/signup/`  
**Permission**: Public  
**Description**: Create a new user account for an existing employee

### 2. Verify Email
**Endpoint**: `POST /api/auth/verify-email/`  
**Permission**: Public  
**Description**: Verify email address with 6-digit code

### 3. Resend Verification
**Endpoint**: `POST /api/auth/resend-verification/`  
**Permission**: Public  
**Description**: Resend verification code for unverified users

### 4. Login
**Endpoint**: `POST /api/auth/login/`  
**Permission**: Public  
**Description**: Authenticate user and get JWT tokens

### 5. Logout
**Endpoint**: `POST /api/auth/logout/`  
**Permission**: Authenticated  
**Description**: Logout user by blacklisting refresh token

### 6. Password Reset Request
**Endpoint**: `POST /api/auth/password-reset/request/`  
**Permission**: Public  
**Description**: Request password reset code

### 7. Password Reset Confirm
**Endpoint**: `POST /api/auth/password-reset/confirm/`  
**Permission**: Public  
**Description**: Confirm reset code and set new password

## Request Examples

### Signup

#### cURL
```bash
curl -X POST https://api.example.com/api/auth/signup/ \
  -H "Content-Type: application/json" \
  -d '{
    "employee_id_or_email": "EMP001",
    "password": "SecurePass123!"
  }'
```

#### Python (requests)
```python
import requests

url = "https://api.example.com/api/auth/signup/"
data = {
    "employee_id_or_email": "EMP001",
    "password": "SecurePass123!"
}

response = requests.post(url, json=data)
print(response.json())
```

#### JavaScript (fetch)
```javascript
const url = 'https://api.example.com/api/auth/signup/';
const data = {
    employee_id_or_email: 'EMP001',
    password: 'SecurePass123!'
};

fetch(url, {
    method: 'POST',
    headers: {
        'Content-Type': 'application/json',
    },
    body: JSON.stringify(data)
})
.then(response => response.json())
.then(data => console.log(data));
```

#### Postman
```
Method: POST
URL: https://api.example.com/api/auth/signup/
Headers:
  Content-Type: application/json
Body (raw JSON):
{
    "employee_id_or_email": "EMP001",
    "password": "SecurePass123!"
}
```

### Verify Email

#### cURL
```bash
curl -X POST https://api.example.com/api/auth/verify-email/ \
  -H "Content-Type: application/json" \
  -d '{
    "user_id": "550e8400-e29b-41d4-a716-446655440000",
    "verification_code": "123456"
  }'
```

#### Python (requests)
```python
import requests

url = "https://api.example.com/api/auth/verify-email/"
data = {
    "user_id": "550e8400-e29b-41d4-a716-446655440000",
    "verification_code": "123456"
}

response = requests.post(url, json=data)
print(response.json())
```

#### JavaScript (fetch)
```javascript
const url = 'https://api.example.com/api/auth/verify-email/';
const data = {
    user_id: '550e8400-e29b-41d4-a716-446655440000',
    verification_code: '123456'
};

fetch(url, {
    method: 'POST',
    headers: {
        'Content-Type': 'application/json',
    },
    body: JSON.stringify(data)
})
.then(response => response.json())
.then(data => console.log(data));
```

### Login

#### cURL
```bash
curl -X POST https://api.example.com/api/auth/login/ \
  -H "Content-Type: application/json" \
  -d '{
    "identifier": "EMP001",
    "password": "SecurePass123!"
  }'
```

#### Python (requests)
```python
import requests

url = "https://api.example.com/api/auth/login/"
data = {
    "identifier": "EMP001",  # or email
    "password": "SecurePass123!"
}

response = requests.post(url, json=data)
print(response.json())
```

#### JavaScript (fetch)
```javascript
const url = 'https://api.example.com/api/auth/login/';
const data = {
    identifier: 'EMP001',  // or email
    password: 'SecurePass123!'
};

fetch(url, {
    method: 'POST',
    headers: {
        'Content-Type': 'application/json',
    },
    body: JSON.stringify(data)
})
.then(response => response.json())
.then(data => {
    // Store tokens
    localStorage.setItem('access_token', data.access);
    localStorage.setItem('refresh_token', data.refresh);
    console.log(data);
});
```

### Logout

#### cURL
```bash
curl -X POST https://api.example.com/api/auth/logout/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer YOUR_ACCESS_TOKEN" \
  -d '{
    "refresh": "YOUR_REFRESH_TOKEN"
  }'
```

#### Python (requests)
```python
import requests

url = "https://api.example.com/api/auth/logout/"
headers = {
    "Authorization": "Bearer YOUR_ACCESS_TOKEN"
}
data = {
    "refresh": "YOUR_REFRESH_TOKEN"
}

response = requests.post(url, json=data, headers=headers)
print(response.json())
```

#### JavaScript (fetch)
```javascript
const url = 'https://api.example.com/api/auth/logout/';
const accessToken = localStorage.getItem('access_token');
const refreshToken = localStorage.getItem('refresh_token');

fetch(url, {
    method: 'POST',
    headers: {
        'Content-Type': 'application/json',
        'Authorization': `Bearer ${accessToken}`
    },
    body: JSON.stringify({
        refresh: refreshToken
    })
})
.then(response => response.json())
.then(data => {
    // Clear tokens
    localStorage.removeItem('access_token');
    localStorage.removeItem('refresh_token');
    console.log(data);
});
```

### Password Reset Request

#### cURL
```bash
curl -X POST https://api.example.com/api/auth/password-reset/request/ \
  -H "Content-Type: application/json" \
  -d '{
    "identifier": "EMP001"
  }'
```

#### Python (requests)
```python
import requests

url = "https://api.example.com/api/auth/password-reset/request/"
data = {
    "identifier": "EMP001"  # or email
}

response = requests.post(url, json=data)
print(response.json())
```

### Password Reset Confirm

#### cURL
```bash
curl -X POST https://api.example.com/api/auth/password-reset/confirm/ \
  -H "Content-Type: application/json" \
  -d '{
    "user_id": "550e8400-e29b-41d4-a716-446655440000",
    "code": "123456",
    "new_password": "NewSecurePass123!"
  }'
```

#### Python (requests)
```python
import requests

url = "https://api.example.com/api/auth/password-reset/confirm/"
data = {
    "user_id": "550e8400-e29b-41d4-a716-446655440000",
    "code": "123456",
    "new_password": "NewSecurePass123!"
}

response = requests.post(url, json=data)
print(response.json())
```

## Response Examples

### Successful Signup
```json
{
    "user_id": "550e8400-e29b-41d4-a716-446655440000",
    "message": "Account created. Please verify your email."
}
```

### Successful Login
```json
{
    "refresh": "eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9...",
    "access": "eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9...",
    "user": {
        "id": "550e8400-e29b-41d4-a716-446655440000",
        "username": "EMP001",
        "email": "john.doe@company.com",
        "is_employee": true,
        "is_verified": true
    }
}
```

### Error Responses

#### Invalid Credentials
```json
{
    "error": "Invalid credentials"
}
```

#### Unverified User
```json
{
    "error": "Email not verified",
    "user_id": "550e8400-e29b-41d4-a716-446655440000",
    "message": "Please verify your email. A new verification code has been sent to your personal and work email accounts."
}
```

#### Validation Error
```json
{
    "employee_id_or_email": ["This field is required."],
    "password": ["This field is required."]
}
```

## Error Handling

### HTTP Status Codes

- `200 OK`: Successful request
- `201 Created`: User account created successfully
- `400 Bad Request`: Invalid request data or validation errors
- `401 Unauthorized`: Authentication failed or unverified user
- `404 Not Found`: User or resource not found
- `412 Precondition Failed`: Email delivery failed

### Error Response Format

```json
{
    "error": "Error message",
    "field_name": ["Field-specific error messages"]
}
```

## Security Features

### Authentication Security

1. **JWT Tokens**
   - Access tokens: Short-lived (typically 5-15 minutes)
   - Refresh tokens: Longer-lived (typically 1-7 days)
   - Refresh tokens can be blacklisted on logout

2. **Password Security**
   - Passwords are hashed using Django's password hashers
   - Password complexity requirements enforced
   - Passwords never logged or exposed

3. **Verification Codes**
   - 6-digit random codes
   - 1-hour expiration
   - Single-use only
   - Sent to multiple email addresses

4. **Rate Limiting**
   - Should be implemented at the API gateway level
   - Recommended limits:
     - Signup: 5 requests per hour per IP
     - Login: 10 requests per 15 minutes per IP
     - Password reset: 3 requests per hour per IP

### Audit Trail

1. **Authentication Logging**
   - All authentication actions logged
   - Includes IP address and user agent
   - Actions: LOGIN, LOGOUT, SIGNUP, PASSWORD_RESET, VERIFICATION

2. **CRUD Logging**
   - All database operations tracked
   - Changes recorded in JSON format
   - User and timestamp recorded

## Email Templates

### Verification Email Template

```html
<!DOCTYPE html>
<html>
<head>
    <title>Email Verification</title>
</head>
<body>
    <h2>Welcome to HRM System</h2>
    <p>Hello {{ employee_name }},</p>
    <p>Your verification code is:</p>
    <h1 style="color: #007bff;">{{ verification_code }}</h1>
    <p>This code will expire at: {{ expires_at }}</p>
    <p>Company: {{ company_name }}</p>
</body>
</html>
```

### Password Reset Email Template

```html
<!DOCTYPE html>
<html>
<head>
    <title>Password Reset</title>
</head>
<body>
    <h2>Password Reset Request</h2>
    <p>Hello {{ employee_name }},</p>
    <p>Your password reset code is:</p>
    <h1 style="color: #dc3545;">{{ reset_code }}</h1>
    <p>This code will expire at: {{ expires_at }}</p>
    <p>If you didn't request this, please ignore this email.</p>
</body>
</html>
```

## Best Practices

### Frontend Implementation

1. **Token Storage**
   - Store access token in memory or sessionStorage
   - Store refresh token in httpOnly cookie or secure storage
   - Never store tokens in localStorage for sensitive applications

2. **Token Refresh**
   - Implement automatic token refresh before expiration
   - Handle 401 responses by refreshing token
   - Logout user if refresh fails

3. **Error Handling**
   - Display user-friendly error messages
   - Handle network errors gracefully
   - Implement retry logic for transient failures

### Backend Configuration

1. **Django Settings**
   ```python
   SIMPLE_JWT = {
       'ACCESS_TOKEN_LIFETIME': timedelta(minutes=15),
       'REFRESH_TOKEN_LIFETIME': timedelta(days=7),
       'ROTATE_REFRESH_TOKENS': True,
       'BLACKLIST_AFTER_ROTATION': True,
       'AUTH_HEADER_TYPES': ('Bearer',),
   }
   ```

2. **CORS Configuration**
   - Configure allowed origins
   - Set appropriate headers
   - Handle preflight requests

3. **Environment Variables**
   - Store sensitive data in environment variables
   - Use different settings for development/production
   - Secure email credentials

## Troubleshooting

### Common Issues

1. **Email Not Received**
   - Check email service configuration
   - Verify employee email addresses
   - Check spam folder
   - Review email logs

2. **Invalid Token Errors**
   - Ensure correct token format
   - Check token expiration
   - Verify token hasn't been blacklisted

3. **CORS Errors**
   - Configure CORS properly
   - Add frontend origin to allowed hosts
   - Handle OPTIONS requests

### Debug Tips

1. Enable Django debug mode (development only)
2. Check authentication logs in database
3. Review email service logs
4. Use Django admin to inspect user status

## Migration Guide

### From Standard Django Auth

1. Create custom user model migration
2. Update existing user records
3. Link users to employee profiles
4. Update authentication backend
5. Implement JWT authentication

### Database Migrations

```bash
python manage.py makemigrations
python manage.py migrate
```

## Support

For issues or questions:
1. Check the logs in AuthenticationLog model
2. Review CRUD logs for database operations
3. Contact system administrator
4. Submit bug reports with full error details