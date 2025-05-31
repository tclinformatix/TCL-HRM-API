import logging
from django.utils import timezone
from typing import List, Union
from .models import Notification, UserNotification, FCMDevice
from business_company.models import Company,CompanyDepartment,CompanyLocation
from employee.models import EmployeeBasicInformation
from authentication.models import HRMUser
from tcl_hrm_api.settings import FIREBASE_CONFIG

try:
    import firebase_admin
    from firebase_admin import credentials, messaging
    FIREBASE_AVAILABLE = True
except ImportError:
    FIREBASE_AVAILABLE = False

logger = logging.getLogger(__name__)

class NotificationService:
    
    def __init__(self):
        self._init_firebase()
    
    def _init_firebase(self):

        if not FIREBASE_AVAILABLE:
            logger.info("Firebase not available - push notifications disabled")
            return
            
        if not firebase_admin._apps:
            try:
                from django.conf import settings
                cred = credentials.Certificate(FIREBASE_CONFIG)
                firebase_admin.initialize_app(cred)
                logger.info("Firebase initialized successfully")

            except Exception as e:
                logger.warning(f"Firebase initialization failed: {e}")
    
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
                if not isinstance(HRMUser,user):
                    raise ValueError(f"No user account found for employee {user}")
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
            queryset = queryset.filter(notification__id__in=notification_ids)
        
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

        if not FIREBASE_AVAILABLE:
            return
        
        devices = FCMDevice.objects.filter(user=user, is_active=True)
        if not devices.exists():
            return
        
        tokens = list(devices.values_list('token', flat=True))
        
        try:
            # Prepare message
            message_data = {
                'notification_id': str(notification.id),
                'notification_type': notification.notification_type,
                'link': notification.link or ''
            }
            
            message = messaging.MulticastMessage(
                notification=messaging.Notification(
                    title=notification.title,
                    body=notification.description[:100] + '...' if len(notification.description) > 100 else notification.description
                ),
                data=message_data,
                tokens=tokens
            )
            
            response = messaging.send_multicast(message)
            
            if response.success_count > 0:
                user_notification.push_sent = True
                user_notification.push_sent_at = timezone.now()
                user_notification.save(update_fields=['push_sent', 'push_sent_at'])
            
            # Handle failed tokens
            if response.failure_count > 0:
                failed_tokens = []
                for idx, resp in enumerate(response.responses):
                    if not resp.success:
                        failed_tokens.append(tokens[idx])
                
                # Deactivate invalid tokens
                if failed_tokens:
                    FCMDevice.objects.filter(token__in=failed_tokens).update(is_active=False)
            
        except Exception as e:
            logger.error(f"Failed to send push notification: {e}")


# notification_service = NotificationService()

# def create_and_send_notification(title: str, 
#                                 description: str,
#                                 users: List[Union[HRMUser, int, str]],
#                                 notification_type: str = 'info',
#                                 link: str = None,
#                                 company: Union[Company, int] = None,
#                                 created_by: Union[HRMUser, int] = None):
 
    
#     notification = notification_service.create_notification(
#         title=title,
#         description=description,
#         notification_type=notification_type,
#         link=link,
#         company=company,
#         created_by=created_by
#     )
    
#     return notification_service.send_to_multiple_users(notification, users)

# def send_employee_notification(employee_id: str, 
#                              title: str, 
#                              description: str,
#                              notification_type: str = 'info',
#                              link: str = None):
#     """Quick function to send notification to an employee"""
    
#     notification = notification_service.create_notification(
#         title=title,
#         description=description,
#         notification_type=notification_type,
#         link=link
#     )
    
#     return notification_service.send_to_user(notification, employee_id)

# def send_company_notification(company_id: int,
#                             title: str,
#                             description: str,
#                             notification_type: str = 'announcement',
#                             link: str = None,
#                             created_by: Union[HRMUser, int] = None):
#     """Quick function to send notification to entire company"""
    
#     notification = notification_service.create_notification(
#         title=title,
#         description=description,
#         notification_type=notification_type,
#         link=link,
#         company=company_id,
#         created_by=created_by
#     )
    
#     return notification_service.send_to_company(notification, company_id)

# def send_department_notification(department_id: int,
#                                title: str,
#                                description: str,
#                                notification_type: str = 'info',
#                                link: str = None,
#                                created_by: Union[HRMUser, int] = None):
#     """Quick function to send notification to a department"""
    
#     notification = notification_service.create_notification(
#         title=title,
#         description=description,
#         notification_type=notification_type,
#         link=link,
#         created_by=created_by
#     )
    
#     return notification_service.send_to_department(notification, department_id)