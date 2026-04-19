#!/usr/bin/env python3
"""
ConfigForge — Universal configuration manager with validation & env overlay
UNIQUE: One tool to manage JSON/YAML/TOML/INI configs with schema validation,
environment variable overlay, secrets masking, and config diffing. Zero deps.
"""
import json, sys, os, re, configparser, hashlib
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any, Optional

__version__ = "1.0.0"


@dataclass
class ValidationError:
    path: str
    message: str
    severity: str = "error"  # error, warning


@dataclass
class ConfigDiff:
    added: dict = field(default_factory=dict)
    removed: dict = field(default_factory=dict)
    changed: dict = field(default_factory=dict)

    @property
    def has_changes(self) -> bool:
        return bool(self.added or self.removed or self.changed)


class ConfigLoader:
    """Load configs from any format."""

    @staticmethod
    def load(path: str) -> dict:
        p = Path(path)
        text = p.read_text()

        if p.suffix in ('.json', '.jsonc'):
            # Strip comments for JSONC
            cleaned = re.sub(r'//.*$', '', text, flags=re.MULTILINE)
            cleaned = re.sub(r'/\*.*?\*/', '', cleaned, flags=re.DOTALL)
            return json.loads(cleaned)

        elif p.suffix in ('.yaml', '.yml'):
            return ConfigLoader._parse_yaml(text)

        elif p.suffix == '.toml':
            return ConfigLoader._parse_toml(text)

        elif p.suffix in ('.ini', '.cfg', '.conf'):
            return ConfigLoader._parse_ini(text)

        elif p.suffix == '.env':
            return ConfigLoader._parse_env(text)

        else:
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return ConfigLoader._parse_env(text)

    @staticmethod
    def _parse_yaml(text: str) -> dict:
        """Simple YAML parser (handles common subset)."""
        result = {}
        stack = [(result, -1)]

        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith('#'):
                continue

            indent = len(line) - len(line.lstrip())
            while stack and indent <= stack[-1][1]:
                stack.pop()

            current = stack[-1][0] if stack else result

            if ':' in stripped:
                key, _, value = stripped.partition(':')
                key = key.strip().strip('"').strip("'")
                value = value.strip()

                if not value:
                    new_dict = {}
                    current[key] = new_dict
                    stack.append((new_dict, indent))
                elif value.startswith('[') and value.endswith(']'):
                    items = [v.strip().strip('"').strip("'") for v in value[1:-1].split(',')]
                    current[key] = [ConfigLoader._cast(i) for i in items if i]
                else:
                    current[key] = ConfigLoader._cast(value.strip('"').strip("'"))
            elif stripped.startswith('- '):
                val = stripped[2:].strip()
                if isinstance(current, dict):
                    last_key = list(current.keys())[-1] if current else None
                    if last_key and isinstance(current[last_key], list):
                        current[last_key].append(ConfigLoader._cast(val))
                    elif last_key and current[last_key] == {}:
                        current[last_key] = [ConfigLoader._cast(val)]

        return result

    @staticmethod
    def _parse_toml(text: str) -> dict:
        """Simple TOML parser (handles common subset)."""
        result = {}
        current_section = result

        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith('#'):
                continue

            if stripped.startswith('[') and stripped.endswith(']'):
                section = stripped[1:-1].strip()
                parts = section.split('.')
                current_section = result
                for part in parts:
                    current_section = current_section.setdefault(part, {})
            elif '=' in stripped:
                key, _, value = stripped.partition('=')
                key = key.strip()
                value = value.strip()

                if value.startswith('"') and value.endswith('"'):
                    current_section[key] = value[1:-1]
                elif value.startswith('[') and value.endswith(']'):
                    items = [v.strip().strip('"') for v in value[1:-1].split(',')]
                    current_section[key] = [ConfigLoader._cast(i) for i in items if i]
                else:
                    current_section[key] = ConfigLoader._cast(value)

        return result

    @staticmethod
    def _parse_ini(text: str) -> dict:
        parser = configparser.ConfigParser()
        parser.read_string(text)
        result = {}
        for section in parser.sections():
            result[section] = dict(parser[section])
        if parser.defaults():
            result["DEFAULT"] = dict(parser.defaults())
        return result

    @staticmethod
    def _parse_env(text: str) -> dict:
        result = {}
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            if '=' in line:
                key, _, value = line.partition('=')
                value = value.strip().strip('"').strip("'")
                result[key.strip()] = value
        return result

    @staticmethod
    def _cast(value: str) -> Any:
        if value.lower() == 'true': return True
        if value.lower() == 'false': return False
        if value.lower() in ('null', 'none', '~'): return None
        try:
            return int(value)
        except ValueError:
            pass
        try:
            return float(value)
        except ValueError:
            pass
        return value


class ConfigValidator:
    """Schema-based validation."""

    TYPES = {"str": str, "int": int, "float": (int, float), "bool": bool, "list": list, "dict": dict}

    def __init__(self, schema: dict):
        self.schema = schema

    def validate(self, config: dict) -> list[ValidationError]:
        errors = []
        self._validate_obj(config, self.schema, "", errors)
        return errors

    def _validate_obj(self, data: dict, schema: dict, path: str, errors: list):
        for key, rules in schema.items():
            full_path = f"{path}.{key}" if path else key
            value = data.get(key)

            if isinstance(rules, dict) and "type" not in rules:
                if value is None:
                    errors.append(ValidationError(full_path, "Missing section"))
                elif isinstance(value, dict):
                    self._validate_obj(value, rules, full_path, errors)
                continue

            if isinstance(rules, str):
                rules = {"type": rules}

            required = rules.get("required", True)
            if value is None:
                if required:
                    errors.append(ValidationError(full_path, "Required field missing"))
                continue

            # Type check
            expected_type = self.TYPES.get(rules.get("type", "str"))
            if expected_type and not isinstance(value, expected_type):
                errors.append(ValidationError(full_path, f"Expected {rules['type']}, got {type(value).__name__}"))

            # Range check
            if "min" in rules and isinstance(value, (int, float)) and value < rules["min"]:
                errors.append(ValidationError(full_path, f"Value {value} below minimum {rules['min']}"))
            if "max" in rules and isinstance(value, (int, float)) and value > rules["max"]:
                errors.append(ValidationError(full_path, f"Value {value} above maximum {rules['max']}"))

            # Pattern check
            if "pattern" in rules and isinstance(value, str):
                if not re.match(rules["pattern"], value):
                    errors.append(ValidationError(full_path, f"Doesn't match pattern: {rules['pattern']}"))

            # Enum check
            if "enum" in rules and value not in rules["enum"]:
                errors.append(ValidationError(full_path, f"Must be one of: {rules['enum']}"))


class ConfigForge:
    """Universal configuration manager."""

    def __init__(self):
        self.data: dict = {}
        self._env_prefix = ""

    def load(self, path: str) -> dict:
        self.data = ConfigLoader.load(path)
        return self.data

    def set_env_prefix(self, prefix: str):
        self._env_prefix = prefix.upper().rstrip("_") + "_"

    def apply_env_overlay(self, data: dict = None, prefix: str = "", separator: str = "__") -> dict:
        """Override config values with environment variables."""
        if data is None:
            data = self.data
        pfx = prefix or self._env_prefix

        for key, value in list(data.items()):
            env_key = f"{pfx}{key}".upper()
            env_val = os.environ.get(env_key)

            if isinstance(value, dict):
                self.apply_env_overlay(value, env_key + separator)
            elif env_val is not None:
                data[key] = ConfigLoader._cast(env_val)

        return data

    def get(self, dotpath: str, default: Any = None) -> Any:
        """Get nested value with dot notation."""
        current = self.data
        for key in dotpath.split('.'):
            if isinstance(current, dict):
                current = current.get(key)
                if current is None:
                    return default
            else:
                return default
        return current

    def set(self, dotpath: str, value: Any):
        """Set nested value with dot notation."""
        keys = dotpath.split('.')
        current = self.data
        for key in keys[:-1]:
            current = current.setdefault(key, {})
        current[keys[-1]] = value

    def validate(self, schema: dict) -> list[ValidationError]:
        return ConfigValidator(schema).validate(self.data)

    def diff(self, other: dict) -> ConfigDiff:
        return self._diff_dicts(self.data, other)

    def _diff_dicts(self, d1: dict, d2: dict, prefix: str = "") -> ConfigDiff:
        result = ConfigDiff()
        all_keys = set(d1.keys()) | set(d2.keys())
        for key in all_keys:
            path = f"{prefix}.{key}" if prefix else key
            if key not in d1:
                result.added[path] = d2[key]
            elif key not in d2:
                result.removed[path] = d1[key]
            elif isinstance(d1[key], dict) and isinstance(d2[key], dict):
                sub = self._diff_dicts(d1[key], d2[key], path)
                result.added.update(sub.added)
                result.removed.update(sub.removed)
                result.changed.update(sub.changed)
            elif d1[key] != d2[key]:
                result.changed[path] = {"old": d1[key], "new": d2[key]}
        return result

    def mask_secrets(self, patterns: list[str] = None) -> dict:
        """Return config with secrets masked."""
        if patterns is None:
            patterns = ["password", "secret", "key", "token", "api_key", "apikey",
                       "auth", "credential", "private"]
        return self._mask_dict(self.data, patterns)

    def _mask_dict(self, d: dict, patterns: list) -> dict:
        result = {}
        for key, value in d.items():
            if isinstance(value, dict):
                result[key] = self._mask_dict(value, patterns)
            elif any(p in key.lower() for p in patterns):
                if isinstance(value, str) and len(value) > 4:
                    result[key] = value[:2] + "*" * (len(value) - 4) + value[-2:]
                else:
                    result[key] = "****"
            else:
                result[key] = value
        return result

    def save(self, path: str, data: dict = None):
        p = Path(path)
        data = data or self.data
        if p.suffix == '.json':
            p.write_text(json.dumps(data, indent=2) + '\n')
        elif p.suffix == '.env':
            lines = [f"{k}={v}" for k, v in self._flatten(data).items()]
            p.write_text('\n'.join(lines) + '\n')
        else:
            p.write_text(json.dumps(data, indent=2) + '\n')

    def _flatten(self, d: dict, prefix: str = "") -> dict:
        result = {}
        for key, value in d.items():
            full = f"{prefix}_{key}" if prefix else key
            if isinstance(value, dict):
                result.update(self._flatten(value, full))
            else:
                result[full.upper()] = str(value)
        return result


def main():
    import argparse
    p = argparse.ArgumentParser(prog="configforge", description="⚙️ Universal Config Manager")
    sub = p.add_subparsers(dest="cmd")

    view = sub.add_parser("view", help="View config file")
    view.add_argument("file")
    view.add_argument("--mask", action="store_true")

    get_cmd = sub.add_parser("get", help="Get a config value")
    get_cmd.add_argument("file")
    get_cmd.add_argument("key")

    val = sub.add_parser("validate", help="Validate config against schema")
    val.add_argument("file")
    val.add_argument("schema")

    df = sub.add_parser("diff", help="Diff two config files")
    df.add_argument("file1")
    df.add_argument("file2")

    args = p.parse_args()
    forge = ConfigForge()

    if args.cmd == "view":
        data = forge.load(args.file)
        forge.apply_env_overlay()
        output = forge.mask_secrets() if args.mask else forge.data
        print(json.dumps(output, indent=2))

    elif args.cmd == "get":
        forge.load(args.file)
        forge.apply_env_overlay()
        value = forge.get(args.key)
        print(json.dumps(value, default=str) if isinstance(value, (dict, list)) else value)

    elif args.cmd == "validate":
        forge.load(args.file)
        schema = json.loads(Path(args.schema).read_text())
        errors = forge.validate(schema)
        if errors:
            print(f"❌ {len(errors)} validation error(s):")
            for e in errors:
                print(f"  {e.severity.upper()}: {e.path} — {e.message}")
        else:
            print("✅ Configuration is valid")

    elif args.cmd == "diff":
        forge.load(args.file1)
        other = ConfigLoader.load(args.file2)
        diff = forge.diff(other)
        if not diff.has_changes:
            print("✅ Configs are identical")
        else:
            if diff.added:
                print("➕ Added:")
                for k, v in diff.added.items():
                    print(f"  {k}: {v}")
            if diff.removed:
                print("➖ Removed:")
                for k, v in diff.removed.items():
                    print(f"  {k}: {v}")
            if diff.changed:
                print("📝 Changed:")
                for k, v in diff.changed.items():
                    print(f"  {k}: {v['old']} → {v['new']}")

    else:
        p.print_help()

if __name__ == "__main__":
    main()
