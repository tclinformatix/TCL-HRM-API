import json
from typing import Dict, Optional, Any
from pathlib import Path


class EmployeeMigrationMapper:

    def __init__(self, mapping_file_path: str):
        self.mapping_file_path = Path(mapping_file_path)
        self.mappings: Dict[str, Any] = {'employees': {}}
        self._load_mappings()

    def _load_mappings(self):
        if self.mapping_file_path.exists():
            try:
                with open(self.mapping_file_path, 'r') as f:
                    loaded = json.load(f)
                for key in self.mappings:
                    if key in loaded:
                        self.mappings[key] = loaded[key]
                print(f"✅ Loaded employee mappings from {self.mapping_file_path}")
                self._print_stats()
            except Exception as e:
                print(f"⚠️  Error loading employee mappings: {e}. Starting fresh.")
        else:
            print(f"ℹ️  No employee mapping file found. Starting fresh.")

    def save(self):
        """Persist current mappings to JSON file."""
        try:
            self.mapping_file_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.mapping_file_path, 'w') as f:
                json.dump(self.mappings, f, indent=2)
            print(f"💾 Employee mappings saved to {self.mapping_file_path}")
        except Exception as e:
            print(f"❌ Error saving employee mappings: {e}")

    def add_mapping(self, old_id, new_id) -> None:
        self.mappings['employees'][str(old_id)] = str(new_id)

    def get_new_pk(self, old_id) -> Optional[str]:
        new_pk = self.mappings['employees'].get(str(old_id))
        return new_pk if new_pk else None

    def has_mapping(self, old_id) -> bool:
        return self.get_new_pk(old_id) is not None

    def get_statistics(self) -> Dict[str, int]:
        return {'employees': len(self.mappings.get('employees', {}))}

    def _print_stats(self) -> None:
        stats = self.get_statistics()
        print("\n📊 Employee Mapping Statistics:")
        for key, count in stats.items():
            print(f"  {key}: {count} records")
        print()
