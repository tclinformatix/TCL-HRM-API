from ..models import Feature

class HierarchicalPermissionMixin:
    """Mixin to handle hierarchical permission logic"""

    def get_feature_hierarchy(self, super_user=False, features_name=[]):
        """Get the hierarchy of features starting from a given feature"""
        hierarchy = {}
        # `select_related`: every child reads `feature.parent_feature` below,
        # which was one query per feature — 283 on each sidebar load, app-wide.
        all_features = Feature.objects.filter(is_active=True).select_related('parent_feature')
        
        for feature in all_features:
            has_permission = super_user or feature.name in features_name

            if feature.parent_feature is None:
                # Root feature.
                #
                # `name` matters as much here as on a child: the frontend builds
                # its permission map from entries that carry one
                # (useMenuPermissions.js), so omitting it left every root module
                # absent from that map and made any top-level leaf menu item
                # invisible no matter what was granted.
                if feature.name not in hierarchy:
                    hierarchy[feature.name] = {
                        'id': feature.id,
                        'name': feature.name,
                        'label': feature.description,
                        'has_permission': has_permission,
                        'children': [],
                    }
            else:
                parent_name = feature.parent_feature.name
                parent_id = feature.parent_feature.id
                parent_label = feature.parent_feature.description
                parent_permission = super_user or parent_name in features_name

                # Create parent if not already in hierarchy (same `name`
                # requirement as the root branch above).
                if parent_name not in hierarchy:
                    hierarchy[parent_name] = {
                        'id': parent_id,
                        'name': parent_name,
                        'label': parent_label,
                        'has_permission': parent_permission,
                        'children': [],
                    }

                # Append the current feature as child
                hierarchy[parent_name]['children'].append({
                    'id': feature.id,
                    'name': feature.name,
                    'has_permission': has_permission,
                    'label': feature.description,
                })

        return hierarchy
    
    def get_all_child_features(self, feature):
        """
        Get all child features using iterative approach (better performance for large hierarchies).
        """
        child_features = []
        features_to_process = [feature]
        
        while features_to_process:
            current_feature = features_to_process.pop(0)
            
            # Get direct children of current feature
            children = Feature.objects.filter(parent_feature=current_feature)
            
            for child in children:
                child_features.append(child)
                features_to_process.append(child)  # Add to queue for processing
        
        return child_features
    
