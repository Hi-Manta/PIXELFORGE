from django import template

register = template.Library()


@register.filter
def ms(value):
    if value is None:
        return "-"
    value = float(value)
    return f"{value:.0f} ms" if value < 1000 else f"{value / 1000:.2f} s"


@register.filter
def signed(value):
    if value is None:
        return "-"
    return f"{value:+.1f}"


@register.filter
def tone(value):
    """CSS class for a quality change."""
    if value is None:
        return ""
    return "up" if value > 0.4 else "down" if value < -0.4 else "flat"
