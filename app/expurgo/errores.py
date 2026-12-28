"""Errores comunes de los servicios de Expurgo."""


class ServiceError(Exception):
    """Error de uso del servicio de Expurgo."""


class NotAnalyzed(ServiceError):
    """Se intenta una operación que requiere un análisis previo."""


class SimulationRequired(ServiceError):
    """La purga no coincide con la última simulación."""


class PurgeBlocked(ServiceError):
    """Purgar ahora pondría en peligro caché que hay que conservar."""


class Busy(ServiceError):
    """Otro proceso de Expurgo está escribiendo en la misma caché o archivo."""
