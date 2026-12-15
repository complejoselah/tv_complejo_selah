# Recuperación de fuentes de Selah

Este sistema reduce cortes y mantiene alternativas. No puede garantizar continuidad cuando falla Internet, el proveedor cierra el servicio o no existe otra fuente válida. No crea ni comparte credenciales, ni elude suscripciones, geobloqueos o DRM.

## Qué hace la TV

- Ante un error de video o 30 segundos sin avance, intenta otra fuente del mismo contenido con espera progresiva. La carga inicial admite 40 segundos.
- Al agotar las alternativas, consulta el catálogo actualizado y hace dos ciclos adicionales, con pausas de 15 y 45 segundos. Después ofrece **Reintentar**. No entra en un bucle permanente contra un servidor caído.
- En películas/episodios conserva la posición cuando la duración de la otra edición es compatible. No mezcla temporadas, episodios ni títulos.
- Pausar, finalizar un video, salir o cambiar de canal cancela la recuperación anterior. Un bloqueo de reproducción automática pide reproducir; no se interpreta como enlace roto.
- YouTube y reproductores web externos no permiten detectar todos los errores desde la página de Selah; cuentan con renovación del catálogo y reintento manual, pero no con detección completa de su video interno.
- Conserva una copia del último catálogo válido para navegar si falla su descarga. Esto no convierte los videos remotos en contenido sin conexión.

## Monitor en GitHub Actions

`Mantener enlaces de Selah` revisa TV a cada hora, en el minuto 17. La revisión general se solicita diariamente a las 03:47 UTC (00:47 de Argentina). GitHub puede retrasar o suspender los cron; la tarea también se puede ejecutar desde **Actions → Mantener enlaces de Selah → Run workflow**.

El monitor tiene límites de tiempo, tráfico y concurrencia, y rota las entradas pendientes cuando una ejecución no alcanza a revisar todo. Los resultados quedan en `config/stream-health.json` y `config/stream-report.json`.

Para reemplazar un enlace requiere dos revisiones fallidas consecutivas de esa misma URL y una alternativa con muestra multimedia válida. HTTP 200 sin video no cuenta. Un 401, 403, 429, restricción regional o cifrado que el comprobador no puede validar queda como **no verificable**: conserva la fuente, porque una prueba desde otro país no demuestra que falle en las cabañas. Un fallo aislado tampoco elimina contenido.

`config/source-registry.json` contiene alternativas y correspondencias de identidad revisadas. La búsqueda periódica consulta catálogos públicos autorizados y sólo acepta el identificador exacto junto con un dominio y ruta aprobados. Para archivos de Archive consulta sus metadatos públicos y utiliza el mismo identificador y archivo en sus servidores publicados. No adivina URLs ni sustituye señales argentinas por variantes extranjeras. Si una fuente cambia de dominio o identidad, requiere revisión del registro antes de admitirse automáticamente.

Las alternativas de las películas se sembraron a partir del paquete STRM verificado. Que un título tenga otra fuente no certifica que sea la misma edición, idioma o duración: por eso se limita la restauración del tiempo. La marca CAM no se añade como alternativa a una fuente sin CAM.

El reproductor lee primero el JSON público de la rama principal con caché desactivada. Esto es necesario porque los commits hechos con `GITHUB_TOKEN` no disparan por sí solos una publicación de GitHub Pages. Así las reparaciones del catálogo llegan a la aplicación sin crear claves adicionales ni modificar permisos de Pages.

## Ejecutar localmente

Python 3.12, sin dependencias externas:

```sh
python tools/monitor_streams.py --scope live
python tools/monitor_streams.py --scope all --apply
python -m unittest discover -s tools -p 'test_monitor_streams.py' -v
node tools/test_stream_resilience.cjs
```

Sin `--apply` sólo informa. Los videos se prueban con muestras pequeñas; no se descargan películas ni episodios completos. Los cambios de JSON son atómicos y preservan categorías, carátulas y episodios. El workflow usa rebase y push normal, sin forzar ni sobrescribir cambios simultáneos.

Documentación: [programaciones de Actions](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule), [limitación de GITHUB_TOKEN y Pages](https://docs.github.com/en/pages/getting-started-with-github-pages/creating-a-github-pages-site).
