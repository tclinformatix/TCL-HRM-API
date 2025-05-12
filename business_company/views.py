from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.db import transaction
import json
from audit.models import CRUDLog
from utils import crud_logging
from utils.crud_logging import CRUDLoggingMixin
from .models import (
    Industry, CompanyGroup, Company, CompanyRelationship,
    CompanyDocument, ExternalContact, CompanyLocation,
    DepartmentType, CompanyDepartment, Designation
)
from .serializers import (
    IndustrySerializer, CompanyGroupSerializer, CompanySerializer,
    CompanyRelationshipSerializer, CompanyDocumentSerializer,
    ExternalContactSerializer, CompanyLocationSerializer,
    DepartmentTypeSerializer, CompanyDepartmentSerializer,
    DesignationSerializer
)