"""
Service Communication - Client

Generic client for making authenticated requests to other microservices.
Handles HMAC signing, retries, logging, and error handling.

Usage:
    from microservice_auth.client import ServiceClient
    
    # Create client for HRM service
    client = ServiceClient('hrm')
    
    # Make requests
    employees = client.get('/api/employees/')
    result = client.post('/api/employees/', data={'name': 'John'})
    
    # With custom headers
    result = client.get('/api/users/', headers={'X-Custom': 'value'})
    
    # Forward user token (for user-context requests)
    result = client.get('/api/profile/', user_token='jwt-token-here')
"""

import requests
import hashlib
import hmac
import time
import json
import logging
from typing import Optional, Dict, Any, Union
from django.conf import settings
from django.utils import timezone

from .registry import ServiceRegistry, ServiceNotFoundError
from .config import get_setting

logger = logging.getLogger(__name__)


class ServiceClientError(Exception):
    """Base exception for service client errors"""
    
    def __init__(self, message: str, status_code: int = None, response: dict = None):
        self.message = message
        self.status_code = status_code
        self.response = response
        super().__init__(self.message)


class ServiceUnavailableError(ServiceClientError):
    """Raised when target service is unavailable"""
    pass


class ServiceAuthenticationError(ServiceClientError):
    """Raised when service authentication fails"""
    pass


class ServiceClient:
    """
    Generic client for service-to-service communication
    
    Features:
    - HMAC-SHA256 request signing
    - Automatic retry with exponential backoff
    - Request/response logging
    - Configurable timeouts
    - User token forwarding
    
    Thread-safe and suitable for production use.
    """
    
    def __init__(
        self,
        target_service: str,
        timeout: int = None,
        retry_count: int = None,
        log_to_db: bool = None
    ):
        """
        Initialize service client
        
        Args:
            target_service: Name of the target service (e.g., 'hrm')
            timeout: Request timeout in seconds (default from settings)
            retry_count: Number of retries on failure (default from settings)
            log_to_db: Whether to log requests to database (default from settings)
        """
        self.target_service = target_service
        self.source_service = ServiceRegistry.get_current_service_name()
        
        # Get service info from registry
        self._service = ServiceRegistry.get_service(target_service)
        
        # Get secret for this service pair
        self._secret = ServiceRegistry.get_secret(
            self.source_service,
            self.target_service
        )
        
        # Configuration
        self.timeout = timeout or get_setting('REQUEST_TIMEOUT', 10)
        self.retry_count = retry_count or get_setting('REQUEST_RETRY_COUNT', 3)
        self.retry_delay = get_setting('REQUEST_RETRY_DELAY', 1)
        self.log_to_db = log_to_db if log_to_db is not None else get_setting('LOG_TO_DATABASE', True)
        
        logger.debug(f"ServiceClient initialized for {self.source_service} -> {target_service}")
        
    
    def _generate_signature(self, timestamp: str, body: str) -> str:
        """
        Generate HMAC-SHA256 signature for request
        
        Signature format: HMAC(secret, "service_name:timestamp:body")
        
        Args:
            timestamp: Unix timestamp as string
            body: Request body as string
        
        Returns:
            Hexadecimal signature string
        """
        message = f"{self.source_service}:{timestamp}:{body}"
        
        signature = hmac.new(
            self._secret.encode('utf-8'),
            message.encode('utf-8'),
            hashlib.sha256
        ).hexdigest()
        
        return signature
    
    def _prepare_headers(
        self,
        body: str,
        extra_headers: Dict[str, str] = None,
        user_token: str = None
    ) -> Dict[str, str]:
        """
        Prepare request headers with authentication
        
        Args:
            body: Request body as string
            extra_headers: Additional headers to include
            user_token: Optional user JWT token to forward
        
        Returns:
            Complete headers dictionary
        """
        timestamp = str(int(time.time()))
        signature = self._generate_signature(timestamp, body)
        
        headers = {
            'Content-Type': 'application/json',
            'X-Service-Name': self.source_service,
            'X-Service-Signature': signature,
            'X-Timestamp': timestamp,
            'User-Agent': f'{self.source_service}-ServiceClient/1.0'
        }
        
        # Forward user token if provided (for user-context requests)
        if user_token:
            headers['Authorization'] = f'Bearer {user_token}'
        
        # Add extra headers
        if extra_headers:
            headers.update(extra_headers)
        
        return headers
    
    def _get_url(self, endpoint: str) -> str:
        """
        Get full URL for endpoint
        
        Args:
            endpoint: API endpoint path
        
        Returns:
            Full URL string
        """
        return self._service.get_full_url(endpoint)
    
    def _log_request(
        self,
        endpoint: str,
        method: str,
        request_body: str,
        response_status: int = None,
        response_body: str = None,
        success: bool = False,
        error_message: str = None,
        duration_ms: int = None
    ):
        """
        Log request to database
        
        Args:
            endpoint: API endpoint
            method: HTTP method
            request_body: Request body
            response_status: HTTP response status
            response_body: Response body
            success: Whether request succeeded
            error_message: Error message if failed
            duration_ms: Request duration in milliseconds
        """
        if not self.log_to_db:
            return
        
        try:
            from .models import ServiceRequestLog
            
            # Truncate bodies if too long
            max_body_length = 10000
            if request_body and len(request_body) > max_body_length:
                request_body = request_body[:max_body_length] + '...[truncated]'
            if response_body and len(response_body) > max_body_length:
                response_body = response_body[:max_body_length] + '...[truncated]'
            
            ServiceRequestLog.objects.create(
                source_service=self.source_service,
                target_service=self.target_service,
                endpoint=endpoint,
                method=method,
                request_body=request_body if get_setting('LOG_REQUEST_BODY', False) else '',
                response_status=response_status,
                response_body=response_body if get_setting('LOG_RESPONSE_BODY', False) else '',
                response_timestamp=timezone.now() if response_status else None,
                duration_ms=duration_ms,
                success=success,
                error_message=error_message or ''
            )
        except Exception as e:
            logger.warning(f"Failed to log service request: {e}")
    
    def _make_request(
        self,
        method: str,
        endpoint: str,
        data: Any = None,
        params: Dict[str, Any] = None,
        headers: Dict[str, str] = None,
        user_token: str = None
    ) -> requests.Response:
        """
        Make HTTP request with retry logic
        
        Args:
            method: HTTP method (GET, POST, PUT, PATCH, DELETE)
            endpoint: API endpoint path
            data: Request body data (will be JSON serialized)
            params: Query parameters
            headers: Extra headers
            user_token: User JWT token to forward
        
        Returns:
            requests.Response object
        
        Raises:
            ServiceUnavailableError: If service is unreachable after retries
            ServiceClientError: For other errors
        """
        url = self._get_url(endpoint)
        body = json.dumps(data) if data else ''
        request_headers = self._prepare_headers(body, headers, user_token)
        
        last_error = None
        start_time = time.time()
        
        for attempt in range(self.retry_count):
            try:
                logger.debug(
                    f"Service request: {method} {url} (attempt {attempt + 1}/{self.retry_count})"
                )
                print(f"URL: {url}")
                
                response = requests.request(
                    method=method,
                    url=url,
                    headers=request_headers,
                    data=body if body else None,
                    params=params,
                    timeout=self.timeout
                )
                duration_ms = int((time.time() - start_time) * 1000)
                
                # Log successful request
                self._log_request(
                    endpoint=endpoint,
                    method=method,
                    request_body=body,
                    response_status=response.status_code,
                    response_body=response.text,
                    success=response.ok,
                    duration_ms=duration_ms
                )
                
                logger.info(
                    f"Service response: {method} {endpoint} -> {response.status_code} "
                    f"({duration_ms}ms)"
                )
                
                return response
                
            except requests.exceptions.Timeout as e:
                last_error = e
                logger.warning(
                    f"Service request timeout: {method} {url} (attempt {attempt + 1})"
                )
                
            except requests.exceptions.ConnectionError as e:
                last_error = e
                logger.warning(
                    f"Service connection error: {method} {url} (attempt {attempt + 1}): {e}"
                )
                
            except requests.exceptions.RequestException as e:
                last_error = e
                logger.error(
                    f"Service request error: {method} {url}: {e}"
                )
                break  # Don't retry on other errors
            
            # Wait before retry (exponential backoff)
            if attempt < self.retry_count - 1:
                wait_time = self.retry_delay * (2 ** attempt)
                logger.debug(f"Retrying in {wait_time}s...")
                time.sleep(wait_time)
        
        # All retries failed
        duration_ms = int((time.time() - start_time) * 1000)
        error_msg = str(last_error) if last_error else "Unknown error"
        
        self._log_request(
            endpoint=endpoint,
            method=method,
            request_body=body,
            success=False,
            error_message=error_msg,
            duration_ms=duration_ms
        )
        
        raise ServiceUnavailableError(
            f"Service '{self.target_service}' unavailable after {self.retry_count} attempts: {error_msg}",
            status_code=503
        )
    
    def request(
        self,
        method: str,
        endpoint: str,
        data: Any = None,
        params: Dict[str, Any] = None,
        headers: Dict[str, str] = None,
        user_token: str = None,
        raise_for_status: bool = True
    ) -> Dict[str, Any]:
        """
        Make a request and return parsed JSON response
        
        Args:
            method: HTTP method
            endpoint: API endpoint
            data: Request body data
            params: Query parameters
            headers: Extra headers
            user_token: User token to forward
            raise_for_status: Raise exception for 4xx/5xx responses
        
        Returns:
            Parsed JSON response as dictionary
        
        Raises:
            ServiceClientError: On error responses (if raise_for_status=True)
            ServiceUnavailableError: If service is unreachable
        """
        response = self._make_request(
            method=method,
            endpoint=endpoint,
            data=data,
            params=params,
            headers=headers,
            user_token=user_token
        )
        
        # Handle error responses
        if raise_for_status and not response.ok:
            try:
                error_data = response.json()
                error_msg = error_data.get('error', error_data.get('detail', response.text))
            except:
                error_msg = response.text
            
            if response.status_code == 401:
                raise ServiceAuthenticationError(
                    f"Authentication failed with {self.target_service}: {error_msg}",
                    status_code=401,
                    response=error_data if 'error_data' in dir() else None
                )
            
            raise ServiceClientError(
                f"Error from {self.target_service}: {error_msg}",
                status_code=response.status_code,
                response=error_data if 'error_data' in dir() else None
            )
        
        # Parse response
        try:
            return response.json()
        except json.JSONDecodeError:
            if response.ok:
                return {'status': 'ok', 'raw': response.text}
            return {}
    
    # Convenience methods
    
    def get(
        self,
        endpoint: str,
        params: Dict[str, Any] = None,
        headers: Dict[str, str] = None,
        user_token: str = None,
        **kwargs
    ) -> Dict[str, Any]:
        """Make GET request"""
        return self.request('GET', endpoint, params=params, headers=headers, 
                          user_token=user_token, **kwargs)
    
    def post(
        self,
        endpoint: str,
        data: Any = None,
        headers: Dict[str, str] = None,
        user_token: str = None,
        **kwargs
    ) -> Dict[str, Any]:
        """Make POST request"""
        print(f"POSR METHIOD ENDPOINT: {endpoint}")
        print(f"Data in post: {data}")
        print(f"KWARGS: {kwargs}")
        return self.request('POST', endpoint, data=data, headers=headers,
                          user_token=user_token, **kwargs)
    
    def put(
        self,
        endpoint: str,
        data: Any = None,
        headers: Dict[str, str] = None,
        user_token: str = None,
        **kwargs
    ) -> Dict[str, Any]:
        """Make PUT request"""
        return self.request('PUT', endpoint, data=data, headers=headers,
                          user_token=user_token, **kwargs)
    
    def patch(
        self,
        endpoint: str,
        data: Any = None,
        headers: Dict[str, str] = None,
        user_token: str = None,
        **kwargs
    ) -> Dict[str, Any]:
        """Make PATCH request"""
        return self.request('PATCH', endpoint, data=data, headers=headers,
                          user_token=user_token, **kwargs)
    
    def delete(
        self,
        endpoint: str,
        headers: Dict[str, str] = None,
        user_token: str = None,
        **kwargs
    ) -> Dict[str, Any]:
        """Make DELETE request"""
        return self.request('DELETE', endpoint, headers=headers,
                          user_token=user_token, **kwargs)
    
    def health_check(self) -> bool:
        """
        Check if target service is healthy
        
        Returns:
            True if service is healthy, False otherwise
        """
        try:
            response = self._make_request(
                method='GET',
                endpoint=self._service.health_endpoint
            )
            print(f"Response: {response}")
            is_healthy = response.status_code == 200
            
            # Update registry
            ServiceRegistry.update_health_status(self.target_service, is_healthy)
            
            return is_healthy
        except:
            ServiceRegistry.update_health_status(self.target_service, False)
            return False

# Convenience function for quick requests
def service_request(
    target_service: str,
    method: str,
    endpoint: str,
    **kwargs
) -> Dict[str, Any]:
    """
    Make a one-off request to a service
    
    Usage:
        from service_comm.client import service_request
        
        result = service_request('hrm', 'GET', '/api/employees/')
        result = service_request('hrm', 'POST', '/api/employees/', data={'name': 'John'})
    """
    client = ServiceClient(target_service)
    return client.request(method, endpoint, **kwargs)
