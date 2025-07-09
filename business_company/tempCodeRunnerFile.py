def generate_company_location_code(company_pk, location_name):
    """Generate a unique location code for a company location"""
    # Take first 3 characters of location name (uppercase)
    location_prefix = location_name[:3].upper()
    
    # Generate a shorter unique identifier using uuid4 (first 8 characters)
    unique_id = str(uuid.uuid4())[:8].upper()
    
    # Combine with company primary key
    generated_code = f"{location_prefix}-{unique_id}-{company_pk}"
    
    return generated_code
class CompanyLocation(models.Model):
    """Different physical locations of a company (HQ, branches, factories, etc.)"""
    LOCATION_TYPES = [
        ('SITE', 'Site'),
        ('PROJECT', 'Project'),
        ('HO', 'Head Office'),
        ('REGIONAL', 'Regional Office'),
        ('HQ', 'Headquarters'),
        ('BRANCH', 'Branch Office'),
        ('FACTORY', 'Factory/Manufacturing'),
        ('WAREHOUSE', 'Warehouse'),
        ('RETAIL', 'Retail Location'),
        ('OTHER', 'Other')
    ]
    
    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    name = models.CharField(max_length=255)
    location_type = models.CharField(max_length=10, choices=LOCATION_TYPES, default='HQ')
    location_id_prefix=models.CharField(default='0', help_text="Enter the location ID prefix which will be used to generate the Employee ID",null=False, blank=False)
    
    address_line1 = models.CharField(max_length=255)
    address_line2 = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100)
    state_province = models.CharField(max_length=100, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    country = CountryField()
    
    phone = PhoneNumberField(blank=True)
    email = models.EmailField(blank=True)

    opening_date = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    # Auto generated codes for departments for program use
    location_code = models.CharField(max_length=20, unique=True, blank=True)
    
    def _generate_unique_location_code(self, max_attempts=10):
        """
        Generate a unique location code with retry logic
        
        Args:
            max_attempts (int): Maximum number of attempts to generate unique code
            
        Returns:
            str: Unique location code
            
        Raises:
            ValidationError: If unable to generate unique code after max attempts
        """
        if not self.company_id:
            raise ValidationError("Company must be set before generating location code")
        
        if not self.name:
            raise ValidationError("Location name must be set before generating location code")
        
        collision_codes = []  # Track collisions for debugging
        
        for attempt in range(max_attempts):
            try:
                potential_code = generate_company_location_code(
                    company_pk=self.company.pk,
                    location_name=self.name
                )
                
                # Check if this code already exists (excluding current instance if updating)
                existing_query = CompanyLocation.objects.filter(location_code=potential_code)
                if self.pk:  # If updating existing record, exclude self
                    existing_query = existing_query.exclude(pk=self.pk)
                
                if not existing_query.exists():
                    return potential_code
                
                # Code collision detected
                collision_codes.append(potential_code)
                
            except Exception as e:
                continue
        
        # If we've exhausted all attempts, raise a validation error
        error_msg = (
            f"Unable to generate unique location code after {max_attempts} attempts. "
            f"Collision codes: {collision_codes}. "
            f"Consider increasing max_attempts or reviewing the code generation logic."
        )
        raise ValidationError(error_msg)
    
    def save(self, *args, **kwargs):
        # Generate location code if it doesn't exist
        if not self.location_code:
            try:
                self.location_code = self._generate_unique_location_code()
            except ValidationError as e:
                raise
        
        super().save(*args, **kwargs)
    
    def regenerate_location_code(self, max_attempts=10, force=False):
        """
        Method to regenerate location code if needed
        
        Args:
            max_attempts (int): Maximum number of attempts to generate unique code
            force (bool): Whether to regenerate even if location_code already exists
            
        Returns:
            str: The new location code
            
        Raises:
            ValidationError: If unable to generate unique code
        """
        if self.location_code and not force:
            return self.location_code
        
        old_code = self.location_code
        try:
            self.location_code = self._generate_unique_location_code(max_attempts=max_attempts)
            self.save()
                
            return self.location_code
            
        except ValidationError as e:
            # Restore old code if regeneration failed
            self.location_code = old_code
            raise
    
    def clean(self):
        """Custom validation"""
        super().clean()
        
        # Validate that we can generate a location code
        if not self.location_code and self.company_id and self.name:
            try:
                # This is just a test - we don't actually save the generated code here
                self._generate_unique_location_code(max_attempts=3)
            except ValidationError as e:
                raise ValidationError({'location_code': str(e)})
    
    def __str__(self):
        return f"{self.name} - {self.location_type} ({self.company.name})"
    
    class Meta:
        verbose_name = "Company Location"
        verbose_name_plural = "Company Locations"
        indexes = [
            models.Index(fields=['location_code']),
            models.Index(fields=['company', 'location_type']),
        ]