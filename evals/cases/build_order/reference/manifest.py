class ManifestError(ValueError):
    def __init__(self, message, line):
        super().__init__(f"line {line}: {message}")
        self.line = line


def parse(text):
    packages = {}
    for number, line in enumerate(text.splitlines(), start=1):
        line = line.partition("#")[0].strip()
        if not line:
            continue
        name, *wanted = line.split(":")
        if len(wanted) != 1:
            raise ManifestError("expected exactly one colon", number)
        if len(name.split()) != 1:
            raise ManifestError("expected one package name before the colon", number)
        packages.setdefault(name.strip(), {}).update(dict.fromkeys(wanted[0].split()))
    return {name: list(deps) for name, deps in packages.items()}
