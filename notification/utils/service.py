import logging
from django.db import transaction
from django.utils import timezone
from typing import List, Union
from ..models import Notification, UserNotification, FCMDevice
from business_company.models import Company,CompanyDepartment,CompanyLocation
from employee.models import EmployeeBasicInformation
from authentication.models import HRMUser
from tcl_hrm_api.settings.base import FIREBASE_CONFIG
import os

try:
    import firebase_admin
    from firebase_admin import credentials, messaging, exceptions as firebase_exceptions
    FIREBASE_AVAILABLE = True
    # FCM's answer for a token that will never work again.
    DEAD_TOKEN_ERRORS = (
        messaging.UnregisteredError,
        messaging.SenderIdMismatchError,
    )
except ImportError:
    FIREBASE_AVAILABLE = False
    DEAD_TOKEN_ERRORS = ()

def _is_dead_token_error(error):
    """
    FCM's answer for a token that will never work again. INVALID_ARGUMENT also
    covers a malformed message, which says nothing about the token, so it only
    counts when FCM blames the token itself.
    """
    if isinstance(error, DEAD_TOKEN_ERRORS):
        return True
    if FIREBASE_AVAILABLE and isinstance(error, firebase_exceptions.InvalidArgumentError):
        return 'registration token' in str(error).lower()
    return False


# Tokens per send_each_for_multicast call.
FCM_MULTICAST_LIMIT = 500

logger = logging.getLogger(__name__)

DEVELOPMENT_BASE_LINK = os.environ.get('DEVELOPMENT_BASE_LINK')
PRODUCTION_BASE_LINK = os.environ.get('PRODUCTION_BASE_LINK')

class NotificationService:
    
    def __init__(self):
        self._init_firebase()
    
    def _init_firebase(self):

        if not FIREBASE_AVAILABLE:
            logger.info("Firebase not available - push notifications disabled")
            return
            
        if not firebase_admin._apps:
            if not FIREBASE_CONFIG.get('project_id') or not FIREBASE_CONFIG.get('private_key'):
                logger.error("Firebase credentials missing from the environment - push notifications disabled")
                return
            try:
                cred = credentials.Certificate(FIREBASE_CONFIG)
                firebase_admin.initialize_app(cred)
                logger.info("Firebase initialized successfully")

            except Exception as e:
                logger.error(f"Firebase initialization failed - push notifications disabled: {e}")
    
    def create_notification(self, title: str, description: str,notification_type: str = 'info',link: str = None,company: Union[Company, int] = None,
                            created_by: Union[HRMUser, int] = None) -> Notification:
        
        '''
        company:
                - Company PK (int)
                - OR
                - Company Instance
        created_by:
                - HRM User PK (int)
                - OR
                - HRM User Instance
        '''
        
        if isinstance(company, int):
            company = Company.objects.get(id=company)
        
        if isinstance(created_by, int):
            created_by = HRMUser.objects.get(id=created_by)
        
        notification = Notification.objects.create(
            title=title,
            description=description,
            notification_type=notification_type,
            link=link,
            company=company,
            created_by=created_by
        )
        
        return notification
    
    def generate_link(self,url):
        '''Creates the full notification url
        DEVELOPEMENT_BASE_LINK and PRODUCTION_BASE_LINK must be set in environment variables and should end with a slash (/)
        Example:
            DEVELOPEMENT_BASE_LINK = 'http://localhost:8000/'
            PRODUCTION_BASE_LINK = 'https://hrm.yourdomain.com/'
        '''
        if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
            link = f'{DEVELOPMENT_BASE_LINK}{url}'
        else:
            link = f'{PRODUCTION_BASE_LINK}{url}'
        return link
    
    def send_to_user(self, notification: Union[Notification, int],user: Union[HRMUser, int, str]) -> UserNotification:
        '''
        notification: 
                    - Notification Instance
                    - OR
                    - Notification PK
        
        user: 
            - HRM User PK
            - OR
            - HRM Instance
            - OR
            - Employee ID (str)
        '''
        
        if isinstance(notification, int):
            notification = Notification.objects.get(id=notification)
        if isinstance(user, int):
            user = HRMUser.objects.get(id=user)
        elif isinstance(user, str):
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=user)
                user = HRMUser.objects.get(employee_profile=employee)
            except EmployeeBasicInformation.DoesNotExist:
                raise ValueError(f"Employee with ID {user} not found")
        

        user_notification, created = UserNotification.objects.get_or_create(
            notification=notification,
            notification_to=user,
            defaults={'push_sent': False}
        )
        
        # Send push notification if this is a new notification
        if created:
            self._send_push_notification(user, notification, user_notification)
        
        return user_notification
    
    def send_to_multiple_users(self, notification: Union[Notification, int],users: List[Union[HRMUser, int, str]]) -> List[UserNotification]:

        '''
        notification:
                    - Notification Instance
                    - OR
                    - Notification PK (int)
        user:
                    - list of HRM Users Instance
                    - OR
                    - list of HRM User PK (int)
                    - OR
                    - list of employee_id (str)
        '''
        
        if isinstance(notification, int):
            notification = Notification.objects.get(id=notification)
        
        user_notifications = []
        
        for user in users:
            try:
                user_notification = self.send_to_user(notification, user)
                user_notifications.append(user_notification)
            except Exception as e:
                logger.error(f"Failed to send notification to user {user}: {e}")
        
        return user_notifications
    
    def send_to_company(self, notification: Union[Notification, int],company: Union[Company, int]) -> List[UserNotification]:

        '''Send notifications to all employees of a company
        
        notification:
                    - Notification Instance 
                    - OR
                    - Notification PK (int)
        company:
                    - Company Instance
                    - OR
                    - Company Pk (int)
        '''
        
        if isinstance(company, int):
            company = Company.objects.get(id=company)
        
        # Get all active employees with user accounts
        employees = EmployeeBasicInformation.objects.filter(
            employee_company=company,
            employee_status='Active'
        )
        
        users = []
        for employee in employees:
            try:
                user_account = HRMUser.objects.get(employee_profile=employee)
                users.append(user_account)
            except:
                print(f"No user account found for the employee {employee.employee_id}")
                logger.error(f"No user account found for the employee {employee.employee_id}")
                
        
        return self.send_to_multiple_users(notification, users)
    
    def send_to_department(self,notification: Union[Notification, int],company:Union[Company, int],department: Union[CompanyDepartment, int]) -> List[UserNotification]:
        """Send notification to all employees in a department of a company
        
        notification:
                    - Notification Instance 
                    - OR
                    - Notification PK (int)
        company:
                    - Company Instance
                    - OR
                    - Company Pk (int)
        department:
                    - Department Instance
                    - OR
                    - Department PK (int)
        """

        if isinstance(department,int):
            department = CompanyDepartment.objects.get(id=department)

        if isinstance(company, int):
            company = Company.objects.get(id=company)
        
        employees = EmployeeBasicInformation.objects.filter(
            employee_department=department,
            employee_company=company,
            employee_status='Active'
        )
        
        users = []
        for employee in employees:
            try:
                user_account = HRMUser.objects.get(employee_profile=employee)
                users.append(user_account)
            except:
                print(f"No user account found for the employee {employee.employee_id}")
                logger.error(f"No user account found for the employee {employee.employee_id}")
        
        return self.send_to_multiple_users(notification, users)
    
    def send_to_location(self,notification: Union[Notification, int],location: Union[CompanyLocation, int],company:Union[Company, int]) -> List[UserNotification]:

        '''
        notification:
                - Notification Instance 
                - OR
                - Notification PK (int)
        location:
                - Company Location Instance
                - OR
                - Compant Location PK (int)
        company:
                - Company Instance
                - OR
                - Company Pk (int)
        
        '''

        if isinstance(location,int):
            location = CompanyLocation.objects.get(id=location)
        
        if isinstance(company, int):
            company = Company.objects.get(id=company)
        
        employees = EmployeeBasicInformation.objects.filter(
            employee_working_location=location,
            employee_company=company,
            employee_status='Active'
        )
        
        users = []
        for employee in employees:
            try:
                user_account = HRMUser.objects.get(employee_profile=employee)
                users.append(user_account)
            except:
                print(f"No user account found for the employee {employee.employee_id}")
                logger.error(f"No user account found for the employee {employee.employee_id}")
        
        return self.send_to_multiple_users(notification, users)
    
    def get_user_notifications(self, user: Union[HRMUser, int, str],unread_only: bool = False,limit: int = None):

        '''
        user: 
            - HRM User PK
            - OR
            - HRM Instance
            - OR
            - Employee ID (str)
        '''
        
        if isinstance(user, int):
            user = HRMUser.objects.get(id=user)
        elif isinstance(user, str):
            employee = EmployeeBasicInformation.objects.get(employee_id=user)
            try:
                user = HRMUser.objects.get(employee_profile=employee)
            except:
                logger.error(f"No user account found for the employee {employee.employee_id}")
                return []
        
        queryset = UserNotification.objects.filter(
            notification_to=user
        ).select_related('notification')
        
        if unread_only:
            queryset = queryset.filter(read=False)
        
        if limit:
            queryset = queryset[:limit]
        
        return queryset.order_by('-created_at')
    
    def get_unread_count(self, user: Union[HRMUser, int, str]) -> int:
        '''
        user: 
            - HRM User PK
            - OR
            - HRM Instance
            - OR
            - Employee ID (str)
        '''
        
        if isinstance(user, int):
            user = HRMUser.objects.get(id=user)
        elif isinstance(user, str):
            employee = EmployeeBasicInformation.objects.get(employee_id=user)
            try:
                user = HRMUser.objects.get(employee_profile=employee)
            except:
                logger.error(f"No user account found for the employee {employee.employee_id}")
                return 0
        
        return UserNotification.objects.filter(
            notification_to=user,
            read=False
        ).count()
    
    def mark_as_read(self, user: Union[HRMUser, int, str], notification_ids: List[str] = None) -> int:

        '''
        user: 
            - HRM User PK
            - OR
            - HRM Instance
            - OR
            - Employee ID (str)
        '''
        
        if isinstance(user, int):
            user = HRMUser.objects.get(id=user)
        elif isinstance(user, str):
            employee = EmployeeBasicInformation.objects.get(employee_id=user)
            try:
                user = HRMUser.objects.get(employee_profile=employee)
            except:
                logger.error(f"No user account found for the employee {employee.employee_id}")
                return 0
        
        queryset = UserNotification.objects.filter(
            notification_to=user,
            read=False
        )
        
        if notification_ids:
            queryset = queryset.filter(pk__in=notification_ids)
        
        count = queryset.update(
            read=True,
            read_at=timezone.now()
        )
        
        return count
    
    def mark_all_as_read(self, user: Union[HRMUser, int, str]) -> int:
        '''
        user: 
            - HRM User PK
            - OR
            - HRM Instance
            - OR
            - Employee ID (str)

        '''
        return self.mark_as_read(user)
    
    def delete_notification(self, notification_id: int) -> bool:
        """Delete a notification (admin only)"""
        try:
            notification = Notification.objects.get(id=notification_id)
            notification.delete()
            return True
        except Notification.DoesNotExist:
            return False
    
    def _send_push_notification(self, user: HRMUser, notification: Notification, user_notification: UserNotification):
        """
        Queue the push for after the surrounding transaction commits, so the
        request never waits on FCM. Sent inline when the task cannot be queued.
        """
        if not FIREBASE_AVAILABLE:
            return
        user_notification_id = user_notification.pk

        def _queue():
            try:
                from ..tasks import send_push_notification_task
                send_push_notification_task.delay(user_notification_id)
            except Exception:
                logger.warning("Could not queue push for user notification %s; sending inline",
                               user_notification_id, exc_info=True)
                try:
                    self.deliver_push(user_notification_id)
                except Exception:
                    logger.exception("Inline push failed for user notification %s", user_notification_id)

        transaction.on_commit(_queue)

    def deliver_push(self, user_notification: Union[UserNotification, int]) -> int:
        """
        Push one user notification to every active device of its recipient.

        Returns the number of devices it reached. Tokens FCM reports as gone
        are switched off; transient failures leave them alone.
        """
        if not FIREBASE_AVAILABLE or not firebase_admin._apps:
            return 0
        if not isinstance(user_notification, UserNotification):
            user_notification = (UserNotification.objects
                                 .select_related('notification', 'notification_to')
                                 .filter(pk=user_notification).first())
            if user_notification is None:
                return 0

        user = user_notification.notification_to
        notification = user_notification.notification
        from .devices import live_device_cutoff
        tokens = list(FCMDevice.objects
                      .filter(user=user, is_active=True, updated_at__gte=live_device_cutoff())
                      .values_list('token', flat=True))
        if not tokens:
            return 0

        description = notification.description or ''
        body = description[:100] + '...' if len(description) > 100 else description
        unread = UserNotification.objects.filter(notification_to=user, read=False).count()
        data = {
            'notification_id': str(notification.id),
            'user_notification_id': str(user_notification.pk),
            'notification_type': notification.notification_type or '',
            'link': notification.link or '',
        }

        delivered = 0
        dead_tokens = []
        for start in range(0, len(tokens), FCM_MULTICAST_LIMIT):
            batch = tokens[start:start + FCM_MULTICAST_LIMIT]
            message = messaging.MulticastMessage(
                tokens=batch,
                notification=messaging.Notification(title=notification.title, body=body),
                data=data,
                android=messaging.AndroidConfig(
                    priority='high',
                    notification=messaging.AndroidNotification(channel_id='default', sound='default'),
                ),
                apns=messaging.APNSConfig(
                    payload=messaging.APNSPayload(aps=messaging.Aps(sound='default', badge=unread)),
                ),
                webpush=messaging.WebpushConfig(
                    headers={'Urgency': 'high'},
                    notification=messaging.WebpushNotification(title=notification.title, body=body),
                    # FCM refuses a non-HTTPS link (and with it the whole message).
                    fcm_options=(messaging.WebpushFCMOptions(link=notification.link)
                                 if (notification.link or '').startswith('https://') else None),
                ),
            )
            try:
                response = messaging.send_each_for_multicast(message)
            except Exception:
                logger.exception("FCM send failed for user notification %s", user_notification.pk)
                continue

            delivered += response.success_count
            for token, result in zip(batch, response.responses):
                if not result.success:
                    if _is_dead_token_error(result.exception):
                        dead_tokens.append(token)
                    else:
                        logger.warning("FCM delivery failed (token kept): %s", result.exception)

        if dead_tokens:
            FCMDevice.objects.filter(token__in=dead_tokens).update(is_active=False)

        if delivered:
            user_notification.push_sent = True
            user_notification.push_sent_at = timezone.now()
            user_notification.save(update_fields=['push_sent', 'push_sent_at'])
        return delivered


notification_service = NotificationService()