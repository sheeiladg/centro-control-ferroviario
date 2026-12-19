"""Describe dónde está un tren con palabras: «a unos 20 km al noroeste de Valladolid».

Se usa una lista de ciudades de referencia (capitales de provincia y ciudades grandes con
estación) y la distancia en línea recta (fórmula del haversine). Es orientativo.
"""
from math import asin, atan2, cos, degrees, radians, sin, sqrt

CITIES = [
    ("A Coruña", 43.362, -8.411), ("Albacete", 38.994, -1.858), ("Alicante", 38.345, -0.481),
    ("Almería", 36.834, -2.464), ("Ávila", 40.656, -4.700), ("Badajoz", 38.879, -6.970),
    ("Barcelona", 41.385, 2.173), ("Bilbao", 43.263, -2.935), ("Burgos", 42.344, -3.697),
    ("Cáceres", 39.475, -6.372), ("Cádiz", 36.527, -6.289), ("Castellón", 39.986, -0.051),
    ("Ciudad Real", 38.985, -3.927), ("Córdoba", 37.888, -4.779), ("Cuenca", 40.070, -2.137),
    ("Girona", 41.979, 2.821), ("Granada", 37.177, -3.599), ("Guadalajara", 40.633, -3.167),
    ("Huelva", 37.261, -6.945), ("Huesca", 42.140, -0.408), ("Jaén", 37.780, -3.785),
    ("León", 42.599, -5.567), ("Lleida", 41.617, 0.620), ("Logroño", 42.466, -2.445),
    ("Lugo", 43.012, -7.556), ("Madrid", 40.417, -3.704), ("Málaga", 36.721, -4.421),
    ("Murcia", 37.992, -1.131), ("Ourense", 42.336, -7.864), ("Oviedo", 43.362, -5.849),
    ("Palencia", 42.010, -4.528), ("Pamplona", 42.812, -1.646), ("Pontevedra", 42.431, -8.644),
    ("Salamanca", 40.970, -5.663), ("San Sebastián", 43.318, -1.981), ("Santander", 43.462, -3.810),
    ("Segovia", 40.948, -4.118), ("Sevilla", 37.389, -5.984), ("Soria", 41.764, -2.464),
    ("Tarragona", 41.119, 1.245), ("Teruel", 40.344, -1.106), ("Toledo", 39.863, -4.027),
    ("València", 39.470, -0.376), ("Valladolid", 41.652, -4.724), ("Vitoria", 42.847, -2.672),
    ("Zamora", 41.503, -5.744), ("Zaragoza", 41.649, -0.889), ("Santiago de Compostela", 42.878, -8.544),
    ("Vigo", 42.240, -8.721), ("Gijón", 43.532, -5.661), ("Ferrol", 43.484, -8.233),
    ("Ponferrada", 42.546, -6.598), ("Miranda de Ebro", 42.686, -2.947), ("Medina del Campo", 41.312, -4.914),
    ("Antequera", 37.019, -4.561), ("Algeciras", 36.131, -5.454), ("Jerez de la Frontera", 36.686, -6.126),
    ("Linares", 38.093, -3.636), ("Calatayud", 41.353, -1.643), ("Tortosa", 40.812, 0.521),
    ("Figueres", 42.267, 2.961), ("Requena", 39.488, -1.101), ("Xàtiva", 38.990, -0.518),
    ("Elche", 38.267, -0.698), ("Cartagena", 37.606, -0.986), ("Mérida", 38.916, -6.344),
    ("Puertollano", 38.687, -4.107), ("Talavera de la Reina", 39.963, -4.831), ("Aranjuez", 40.032, -3.604),
]
DIRECTIONS = ["norte", "noreste", "este", "sureste", "sur", "suroeste", "oeste", "noroeste"]


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2, dl = radians(lat1), radians(lat2), radians(lon2 - lon1)
    a = sin((p2 - p1) / 2) ** 2 + cos(p1) * cos(p2) * sin(dl / 2) ** 2
    return 2 * 6371 * asin(sqrt(a))


def direction(lat_from: float, lon_from: float, lat_to: float, lon_to: float) -> str:
    """Punto cardinal (de 8) en el que está «to» visto desde «from»."""
    p1, p2, dl = radians(lat_from), radians(lat_to), radians(lon_to - lon_from)
    bearing = degrees(atan2(sin(dl) * cos(p2), cos(p1) * sin(p2) - sin(p1) * cos(p2) * cos(dl))) % 360
    return DIRECTIONS[round(bearing / 45) % 8]


def describe(lat: float, lon: float) -> str:
    name, clat, clon = min(CITIES, key=lambda c: distance_km(lat, lon, c[1], c[2]))
    km = distance_km(lat, lon, clat, clon)
    if km < 4:
        return f"en {name} o muy cerca"
    return f"a unos {round(km)} km al {direction(clat, clon, lat, lon)} de {name}"
