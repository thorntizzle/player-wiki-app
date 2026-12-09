"""Raw recipes for the fixed stock classes used by private read adapters.

These callers run at stock application import, before extension configuration.
Unsupported declarations disable reuse; no descriptor is resolved or unwrapped.
This module is not a class registry or a public provider admission API.
"""
from types import CodeType, FunctionType, GetSetDescriptorType, MemberDescriptorType


_MISSING = object()


def _capture_class_recipe(cls, *, functions=(), inherited=(), absent=(),
                          getsets=(), slots=False):
    if type(cls) is not type:
        return None
    mro = type.__getattribute__(cls, "__mro__")
    if len(mro) != 2 or mro[0] is not cls or mro[1] is not object:
        return None
    namespace = type.__getattribute__(cls, "__dict__")
    if any(type(name) is not str for name in namespace):
        return None
    entries = []
    for names, kind in ((functions, FunctionType), (getsets, GetSetDescriptorType)):
        for name in names:
            value = namespace.get(name, _MISSING)
            if type(value) is not kind:
                return None
            if (kind is GetSetDescriptorType
                    and (value.__objclass__ is not cls or value.__name__ != name)):
                return None
            entries.append((name, value))
    base = type.__getattribute__(object, "__dict__")
    for names, required_base in ((inherited, True), (absent, False)):
        for name in names:
            if name in namespace or (name in base) is not required_base:
                return None
            entries.append((name, _MISSING))
    if slots:
        names = namespace.get("__slots__", _MISSING)
        if (type(names) is not tuple or len(names) > 64
                or any(type(name) is not str for name in names)):
            return None
        entries.append(("__slots__", names))
        for name in names:
            value = namespace.get(name, _MISSING)
            if (type(value) is not MemberDescriptorType
                    or value.__objclass__ is not cls or value.__name__ != name):
                return None
            entries.append((name, value))
    return cls, mro, tuple(entries)


def _class_recipe_matches(recipe):
    if recipe is None:
        return False
    cls, mro, entries = recipe
    if type(cls) is not type or type.__getattribute__(cls, "__mro__") is not mro:
        return False
    namespace = type.__getattribute__(cls, "__dict__")
    if any(type(name) is not str for name in namespace):
        return False
    return all(namespace.get(name, _MISSING) is value for name, value in entries)


def _capture_function_recipe(function, *, allow_empty_tuple=False):
    """Finite import-time recipe for skipped stock read interpretation only."""
    if type(function) is not FunctionType or function.__closure__ is not None:
        return None
    defaults = function.__defaults__
    keywords = function.__kwdefaults__
    atoms = (type(None), bool, int, float, str, bytes)

    def supported_default(value):
        return type(value) in atoms or (allow_empty_tuple and type(value) is tuple and not value)

    if ((defaults is not None and (type(defaults) is not tuple
            or any(not supported_default(value) for value in defaults)))
            or (keywords is not None and (type(keywords) is not dict
                or any(type(key) is not str or not supported_default(value)
                       for key, value in keywords.items())))):
        return None
    binding_recipe = _capture_function_bindings(function)
    if binding_recipe is None:
        return None
    return (function, function.__code__, defaults, keywords,
            tuple((keywords or {}).items()), *binding_recipe)


def _capture_function_bindings(function):
    namespace, builtins = function.__globals__, function.__builtins__
    if type(namespace) is not dict or type(builtins) is not dict:
        return None
    pending, names = [function.__code__], set()
    while pending:
        code = pending.pop()
        names.update(code.co_names)
        pending.extend(item for item in code.co_consts if type(item) is CodeType)
    bindings = tuple((name, name in namespace,
        namespace[name] if name in namespace else builtins.get(name, _MISSING))
        for name in sorted(names))
    return namespace, builtins, bindings


def _function_recipe_matches(recipe, function):
    if recipe is None or function is not recipe[0]:
        return False
    original, code, defaults, keywords, values, namespace, builtins, bindings = recipe
    if (function.__code__ is not code or function.__defaults__ is not defaults
            or function.__kwdefaults__ is not keywords or function.__closure__ is not None
            or function.__globals__ is not namespace or function.__builtins__ is not builtins):
        return False
    if keywords is not None:
        if (len(keywords) != len(values) or any(type(name) is not str for name in keywords)
                or any(name not in keywords or keywords[name] is not value for name, value in values)):
            return False
    return all((name in namespace) is local
        and (namespace[name] if local else builtins.get(name, _MISSING)) is value
        for name, local, value in bindings)


def _group_function_recipes(providers):
    """Keep every function check and consolidate shared namespace bindings."""
    functions = []
    binding_recipes = []
    for provider_namespace, name, recipe in providers:
        if recipe is None:
            return None
        functions.append((provider_namespace, name, (*recipe[:-1], ())))
        binding_recipes.append(recipe[-3:])
    return tuple(functions), _group_function_bindings(binding_recipes)


def _group_function_bindings(recipes):
    bindings_by_namespace = {}
    for recipe in recipes:
        if recipe is None:
            return None
        namespace, builtins, bindings = recipe
        group = bindings_by_namespace.setdefault((id(namespace), id(builtins)), (namespace, builtins, {}))
        for binding in bindings:
            name, local, value = binding
            group[2][name, local, id(value)] = binding
    return tuple(
        (namespace, builtins, tuple(bindings.values()))
        for namespace, builtins, bindings in bindings_by_namespace.values()
    )


def _function_recipe_group_matches(group):
    if group is None:
        return False
    functions, namespace_bindings = group
    for namespace, name, recipe in functions:
        if not _function_recipe_matches(recipe, namespace.get(name)):
            return False
    return _function_binding_groups_match(namespace_bindings)


def _function_binding_groups_match(groups):
    if groups is None:
        return False
    for namespace, builtins, bindings in groups:
        for name, local, value in bindings:
            if ((name in namespace) is not local
                    or (namespace[name] if local else builtins.get(name, _MISSING)) is not value):
                return False
    return True
