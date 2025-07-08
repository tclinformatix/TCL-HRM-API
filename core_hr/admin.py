from django.contrib import admin
from . models import DocumentCategory,DocumentType,DocumentRequest,DocumentRecieved,DocumentFile,DocumentTag

@admin.register(DocumentCategory)
class DocumentCategoryAdmin(admin.ModelAdmin):
    list_display=[
        'id','document_category_name','created_at','updated_at'
    ]

@admin.register(DocumentType)
class DocumentTypeAdmin(admin.ModelAdmin):
    list_display=[
        'id','document_category','document_type_name','document_type_description'
    ]

@admin.register(DocumentRequest)
class DocumentRequestAdmin(admin.ModelAdmin):
    list_display=[
        'id','requester','assigned_to','priority','submission_deadline'
    ]

@admin.register(DocumentRecieved)
class DocumentRecievedAdmin(admin.ModelAdmin):
    list_display=[
        'id','document_request','uploaded_by','status','document_upload_date',
        'approved_at','approved_by'
    ]

@admin.register(DocumentFile)
class DocumentFileAdmin(admin.ModelAdmin):
    list_display=[
        'id','uploaded_by','upload_date'
    ]

@admin.register(DocumentTag)
class DocumentTagAdmin(admin.ModelAdmin):
    list_display=[
        'id','tagged_by','created_at'
    ]