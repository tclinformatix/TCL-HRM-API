from rest_framework import status
from rest_framework.response import Response
import os
from django.conf import settings
from django.http import HttpResponse

class Export:

    def __init__(self,request):
        self.request = request

    def export_saved_file(self):
        token = self.request.query_params.get('token')
        if not token:
            return {'detail': 'Token is required.'},status.HTTP_400_BAD_REQUEST

        temp_dir = os.path.join(settings.MEDIA_ROOT, 'Temporary_Files')
        try:
            matched = [f for f in os.listdir(temp_dir) if f.startswith(f"{token}_")]
        except FileNotFoundError:
            return {'detail': 'File not found or already downloaded.'},status.HTTP_404_NOT_FOUND

        if not matched:
            return {'detail': 'File not found or already downloaded.'},status.HTTP_404_NOT_FOUND

        file_name = matched[0]
        file_path = os.path.join(temp_dir, file_name)
        original_name = file_name[len(token) + 1:] 

        with open(file_path, 'rb') as f:
            content = f.read()

        os.remove(file_path)

        response = HttpResponse(
            content,
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        response['Content-Disposition'] = f'attachment; filename="{original_name}"'
        return response, status.HTTP_200_OK
