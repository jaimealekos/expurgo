# Módulo `bloqueo`

Responsabilidad: que dos instancias de Expurgo (ventana y consola, o dos ventanas) no escriban a la vez en la misma caché ni en el mismo archivo de fotos.

## Interfaz pública
```python
@contextmanager
def exclusive(*paths: str) -> Iterator[None]   # Busy (errores.py) si otro proceso o hilo tiene alguna
```
- Un mutex con nombre de Windows por carpeta (`norm(path)`); no espera; rutas vacías, ignoradas.
- Reentrante en el mismo hilo. Si el proceso muere, Windows lo suelta.
- Lo toman los servicios (`servicio`, `servicio_fotos`) alrededor de toda operación que escribe, no los módulos de abajo.
