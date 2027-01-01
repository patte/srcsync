"""The scenarios, one file per topic. Each starts from wiped machines and a wiped hub."""

TOPICS = ("hub", "handover", "index", "conflicts", "projects", "rules", "run", "options", "install", "mac")
ALL = {}


def scenario(function):
    ALL[f"{function.__module__.rsplit('.', 1)[-1]}.{function.__name__}"] = function
    return function
