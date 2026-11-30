from .engine import versions


def engine(request):
    return {"versions": versions()}
