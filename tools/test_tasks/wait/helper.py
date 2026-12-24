"""A helper module, to check that a task folder's main.py can import its siblings."""


def describe(inputs, output) -> str:
    return f"wait: {len(inputs)} input(s) -> {output.name}\nin: {inputs[0].name if inputs else ''}"
