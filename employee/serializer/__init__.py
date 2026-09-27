"""
Employee serializers, one module per information block.

Each module exposes four serializers — ``List``, ``Detail``, ``Create`` and
``Update`` — so a viewset can pick the shape it needs per action:

    def get_serializer_class(self):
        if self.action == 'list':
            return EmployeeBasicInformationListSerializer
        if self.action == 'create':
            return EmployeeBasicInformationCreateSerializer
        if self.action in ('update', 'partial_update'):
            return EmployeeBasicInformationUpdateSerializer
        return EmployeeBasicInformationDetailSerializer
"""

from .employee_serializer.employee_basic_information_serializer import (
    EmployeeBasicInformationListSerializer,
    EmployeeBasicInformationDetailSerializer,
    EmployeeBasicInformationCreateSerializer,
    EmployeeBasicInformationUpdateSerializer,
)
from .employee_serializer.employee_personal_information_serializer import (
    EmployeePersonalInformationListSerializer,
    EmployeePersonalInformationDetailSerializer,
    EmployeePersonalInformationCreateSerializer,
    EmployeePersonalInformationUpdateSerializer,
)
from .employee_serializer.employee_educational_information_serializer import (
    EmployeeEducationalInformationListSerializer,
    EmployeeEducationalInformationDetailSerializer,
    EmployeeEducationalInformationCreateSerializer,
    EmployeeEducationalInformationUpdateSerializer,
)
from .employee_serializer.employee_work_experience_serializer import (
    EmployeeWorkExperienceListSerializer,
    EmployeeWorkExperienceDetailSerializer,
    EmployeeWorkExperienceCreateSerializer,
    EmployeeWorkExperienceUpdateSerializer,
)
from .employee_serializer.employee_nationality_information_serializer import (
    EmployeeNationalityInformationListSerializer,
    EmployeeNationalityInformationDetailSerializer,
    EmployeeNationalityInformationCreateSerializer,
    EmployeeNationalityInformationUpdateSerializer,
)
from .employee_serializer.employee_contact_information_serializer import (
    EmployeeContactInformationListSerializer,
    EmployeeContactInformationDetailSerializer,
    EmployeeContactInformationCreateSerializer,
    EmployeeContactInformationUpdateSerializer,
)
from .employee_serializer.employee_emergency_contact_information_serializer import (
    EmployeeEmergencyContactInformationListSerializer,
    EmployeeEmergencyContactInformationDetailSerializer,
    EmployeeEmergencyContactInformationCreateSerializer,
    EmployeeEmergencyContactInformationUpdateSerializer,
)
from .employee_serializer.employee_medical_history_serializer import (
    EmployeeMedicalHistoryListSerializer,
    EmployeeMedicalHistoryDetailSerializer,
    EmployeeMedicalHistoryCreateSerializer,
    EmployeeMedicalHistoryUpdateSerializer,
)
from .employee_serializer.employee_police_case_information_serializer import (
    EmployeePoliceCaseInformationListSerializer,
    EmployeePoliceCaseInformationDetailSerializer,
    EmployeePoliceCaseInformationCreateSerializer,
    EmployeePoliceCaseInformationUpdateSerializer,
)
from .employee_serializer.employee_bank_information_serializer import (
    EmployeeBankInformationListSerializer,
    EmployeeBankInformationDetailSerializer,
    EmployeeBankInformationCreateSerializer,
    EmployeeBankInformationUpdateSerializer,
)
from .employee_serializer.employee_work_schedule_serializer import (
    EmployeeWorkScheduleListSerializer,
    EmployeeWorkScheduleDetailSerializer,
    EmployeeWorkScheduleCreateSerializer,
    EmployeeWorkScheduleUpdateSerializer,
)
from .employee_serializer.employee_salary_structure_serializer import (
    EmployeeSalaryStructureListSerializer,
    EmployeeSalaryStructureDetailSerializer,
    EmployeeSalaryStructureCreateSerializer,
    EmployeeSalaryStructureUpdateSerializer,
)
from .employee_serializer.employee_status_change_audit_serializer import (
    EmployeeStatusChangeAuditListSerializer,
)
from .employee_resignation.employee_resignation_serializer import (
    EmployeeResignationListSerializer,
    EmployeeResignationDetailSerializer,
    EmployeeResignationCreateSerializer,
    EmployeeResignationUpdateSerializer,
)

__all__ = [
    'EmployeeBasicInformationListSerializer',
    'EmployeeBasicInformationDetailSerializer',
    'EmployeeBasicInformationCreateSerializer',
    'EmployeeBasicInformationUpdateSerializer',

    'EmployeePersonalInformationListSerializer',
    'EmployeePersonalInformationDetailSerializer',
    'EmployeePersonalInformationCreateSerializer',
    'EmployeePersonalInformationUpdateSerializer',

    'EmployeeEducationalInformationListSerializer',
    'EmployeeEducationalInformationDetailSerializer',
    'EmployeeEducationalInformationCreateSerializer',
    'EmployeeEducationalInformationUpdateSerializer',

    'EmployeeWorkExperienceListSerializer',
    'EmployeeWorkExperienceDetailSerializer',
    'EmployeeWorkExperienceCreateSerializer',
    'EmployeeWorkExperienceUpdateSerializer',

    'EmployeeNationalityInformationListSerializer',
    'EmployeeNationalityInformationDetailSerializer',
    'EmployeeNationalityInformationCreateSerializer',
    'EmployeeNationalityInformationUpdateSerializer',

    'EmployeeContactInformationListSerializer',
    'EmployeeContactInformationDetailSerializer',
    'EmployeeContactInformationCreateSerializer',
    'EmployeeContactInformationUpdateSerializer',

    'EmployeeEmergencyContactInformationListSerializer',
    'EmployeeEmergencyContactInformationDetailSerializer',
    'EmployeeEmergencyContactInformationCreateSerializer',
    'EmployeeEmergencyContactInformationUpdateSerializer',

    'EmployeeMedicalHistoryListSerializer',
    'EmployeeMedicalHistoryDetailSerializer',
    'EmployeeMedicalHistoryCreateSerializer',
    'EmployeeMedicalHistoryUpdateSerializer',

    'EmployeePoliceCaseInformationListSerializer',
    'EmployeePoliceCaseInformationDetailSerializer',
    'EmployeePoliceCaseInformationCreateSerializer',
    'EmployeePoliceCaseInformationUpdateSerializer',

    'EmployeeBankInformationListSerializer',
    'EmployeeBankInformationDetailSerializer',
    'EmployeeBankInformationCreateSerializer',
    'EmployeeBankInformationUpdateSerializer',

    'EmployeeWorkScheduleListSerializer',
    'EmployeeWorkScheduleDetailSerializer',
    'EmployeeWorkScheduleCreateSerializer',
    'EmployeeWorkScheduleUpdateSerializer',

    'EmployeeSalaryStructureListSerializer',
    'EmployeeSalaryStructureDetailSerializer',
    'EmployeeSalaryStructureCreateSerializer',
    'EmployeeSalaryStructureUpdateSerializer',

    'EmployeeStatusChangeAuditListSerializer',

    'EmployeeResignationListSerializer',
    'EmployeeResignationDetailSerializer',
    'EmployeeResignationCreateSerializer',
    'EmployeeResignationUpdateSerializer',
]
