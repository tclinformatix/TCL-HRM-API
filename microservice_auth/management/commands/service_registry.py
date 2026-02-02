"""
Service Communication - Management Command

Django management command to setup and manage service registry.

Usage:
    # Register a service
    python manage.py service_registry register hrm "Human Resource Management" https://hrm.company.com
    
    # List all services
    python manage.py service_registry list
    
    # Check health of all services
    python manage.py service_registry health
    
    # Setup credential pair
    python manage.py service_registry credential erp hrm
    
    # Generate secret
    python manage.py service_registry generate-secret
"""
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
import secrets
import requests


class Command(BaseCommand):
    help = 'Manage service registry'
    
    def add_arguments(self, parser):
        subparsers = parser.add_subparsers(dest='action', help='Action to perform')
        
        # Register command
        register_parser = subparsers.add_parser('register', help='Register a service')
        register_parser.add_argument('name', help='Service name (e.g., hrm)')
        register_parser.add_argument('display_name', help='Display name')
        register_parser.add_argument('base_url', help='Base URL')
        register_parser.add_argument('--description', default='', help='Description')
        register_parser.add_argument('--health-endpoint', default='/api/health/', help='Health endpoint')
        
        # List command
        subparsers.add_parser('list', help='List all services')
        
        # Health command
        health_parser = subparsers.add_parser('health', help='Check health of services')
        health_parser.add_argument('--service', help='Specific service to check')
        
        # Credential command
        cred_parser = subparsers.add_parser('credential', help='Setup credential pair')
        cred_parser.add_argument('source', help='Source service name')
        cred_parser.add_argument('target', help='Target service name')
        cred_parser.add_argument('--bidirectional', action='store_true', help='Create both directions')
        
        # Generate secret command
        secret_parser = subparsers.add_parser('generate-secret', help='Generate a secure secret')
        secret_parser.add_argument('--length', type=int, default=32, help='Secret length')
        
        # Clear cache command
        subparsers.add_parser('clear-cache', help='Clear registry cache')
        
        # Endpoint command
        endpoint_parser = subparsers.add_parser('endpoint', help='Register an endpoint')
        endpoint_parser.add_argument('service', help='Service name')
        endpoint_parser.add_argument('name', help='Endpoint name')
        endpoint_parser.add_argument('path', help='URL path')
        endpoint_parser.add_argument('--method', default='GET', help='HTTP method')
        endpoint_parser.add_argument('--description', default='', help='Description')
    
    def handle(self, *args, **options):
        action = options.get('action')
        
        if not action:
            self.stdout.write(self.style.ERROR('Please specify an action. Use --help for options.'))
            return
        
        handler = getattr(self, f'handle_{action.replace("-", "_")}', None)
        if handler:
            handler(options)
        else:
            self.stdout.write(self.style.ERROR(f'Unknown action: {action}'))
    
    def handle_register(self, options):
        """Register a new service"""
        from microservice_auth.registry import ServiceRegistry
        
        service, created = ServiceRegistry.register_service(
            name=options['name'],
            display_name=options['display_name'],
            base_url=options['base_url'],
            description=options.get('description', ''),
            health_endpoint=options.get('health_endpoint', '/api/health/')
        )
        
        if created:
            self.stdout.write(self.style.SUCCESS(f'✓ Registered service: {service.name}'))
        else:
            self.stdout.write(self.style.WARNING(f'↻ Updated service: {service.name}'))
        
        self.stdout.write(f'  URL: {service.base_url}')
        self.stdout.write(f'  Health: {service.health_endpoint}')
    
    def handle_list(self, options):
        """List all services"""
        from microservice_auth.models import Service
        
        services = Service.objects.all()
        
        if not services.exists():
            self.stdout.write(self.style.WARNING('No services registered'))
            return
        
        self.stdout.write(self.style.SUCCESS(f'\nRegistered Services ({services.count()}):'))
        self.stdout.write('-' * 80)
        
        for svc in services:
            status = '●' if svc.is_active else '○'
            health = '✓' if svc.is_healthy else '✗'
            
            self.stdout.write(
                f'{status} {svc.name:15} {health} {svc.display_name:30} {svc.base_url}'
            )
        
        self.stdout.write('-' * 80)
        self.stdout.write('● = Active, ○ = Inactive, ✓ = Healthy, ✗ = Unhealthy')
    
    def handle_health(self, options):
        """Check health of services"""
        from microservice_auth.models import Service
        from microservice_auth.registry import ServiceRegistry
        
        service_name = options.get('service')
        
        if service_name:
            services = Service.objects.filter(name=service_name)
        else:
            services = Service.objects.filter(is_active=True)
        
        if not services.exists():
            self.stdout.write(self.style.WARNING('No services to check'))
            return
        
        self.stdout.write(self.style.SUCCESS(f'\nHealth Check Results:'))
        self.stdout.write('-' * 60)
        
        for svc in services:
            try:
                url = svc.get_full_url(svc.health_endpoint)
                response = requests.get(url, timeout=5)
                is_healthy = response.status_code == 200
                
                ServiceRegistry.update_health_status(svc.name, is_healthy)
                
                if is_healthy:
                    self.stdout.write(
                        self.style.SUCCESS(f'✓ {svc.name:15} Healthy ({response.status_code})')
                    )
                else:
                    self.stdout.write(
                        self.style.ERROR(f'✗ {svc.name:15} Unhealthy ({response.status_code})')
                    )
            except requests.RequestException as e:
                ServiceRegistry.update_health_status(svc.name, False)
                self.stdout.write(
                    self.style.ERROR(f'✗ {svc.name:15} Unreachable ({str(e)[:30]})')
                )
        
        self.stdout.write('-' * 60)
    
    def handle_credential(self, options):
        """Setup credential pair"""
        from microservice_auth.registry import ServiceRegistry
        
        source = options['source']
        target = options['target']
        bidirectional = options.get('bidirectional', False)
        
        # Create credential pair
        cred, created = ServiceRegistry.register_credential(source, target)
        
        if created:
            self.stdout.write(self.style.SUCCESS(f'✓ Created credential: {source} → {target}'))
        else:
            self.stdout.write(self.style.WARNING(f'↻ Updated credential: {source} → {target}'))
        
        self.stdout.write(f'  Set env var: {cred.get_secret_env_var_name()}')
        
        if bidirectional:
            cred_rev, created_rev = ServiceRegistry.register_credential(target, source)
            
            if created_rev:
                self.stdout.write(self.style.SUCCESS(f'✓ Created credential: {target} → {source}'))
            else:
                self.stdout.write(self.style.WARNING(f'↻ Updated credential: {target} → {source}'))
            
            self.stdout.write(f'  Set env var: {cred_rev.get_secret_env_var_name()}')
    
    def handle_generate_secret(self, options):
        """Generate a secure secret"""
        length = options.get('length', 32)
        secret = secrets.token_urlsafe(length)
        
        self.stdout.write(self.style.SUCCESS(f'\nGenerated Secret:'))
        self.stdout.write('-' * 60)
        self.stdout.write(secret)
        self.stdout.write('-' * 60)
        self.stdout.write(f'\nAdd to your .env file or environment:')
        self.stdout.write('SERVICE_SECRET_SOURCE_TO_TARGET=' + secret)
    
    def handle_clear_cache(self, options):
        """Clear registry cache"""
        from microservice_auth.registry import ServiceRegistry
        
        ServiceRegistry.clear_cache()
        self.stdout.write(self.style.SUCCESS('✓ Registry cache cleared'))
    
    def handle_endpoint(self, options):
        """Register an endpoint"""
        from microservice_auth.models import ServiceEndpoint
        from microservice_auth.registry import ServiceRegistry
        
        service = ServiceRegistry.get_service(options['service'], allow_inactive=True)
        
        endpoint, created = ServiceEndpoint.objects.update_or_create(
            service=service,
            name=options['name'],
            defaults={
                'path': options['path'],
                'method': options.get('method', 'GET').upper(),
                'description': options.get('description', ''),
                'is_active': True
            }
        )
        
        if created:
            self.stdout.write(self.style.SUCCESS(
                f'✓ Registered endpoint: {service.name}:{endpoint.name}'
            ))
        else:
            self.stdout.write(self.style.WARNING(
                f'↻ Updated endpoint: {service.name}:{endpoint.name}'
            ))
        
        self.stdout.write(f'  {endpoint.method} {endpoint.path}')
