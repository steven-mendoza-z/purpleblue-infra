# Plantillas de topología

Copia el contenido de `topology-1`, `topology-2` o `topology-3` al repositorio consumidor y ajusta `purpleblue-deploy.yml`, los archivos de configuración y el workflow. Cada carpeta incluye el manifiesto que consume `deploy-compose.yml` y un workflow llamador.

- **Topology 1**: una instalación central Purpleblue. Ejecuta `deployment_id: central`.
- **Topology 2**: dos entornos aislados: la copia Purpleblue (`purpleblue`) y el entorno de negocio (`business`). Ejecuta el workflow dos veces, una por cada `deployment_id`; cada Environment de GitHub debe tener su propia VM, variables y secretos.
- **Topology 3**: una instalación integrada con servicios Purpleblue y de negocio en un mismo Gateway. Ejecuta `deployment_id: integrated`.

Antes de ejecutar, reemplaza `OWNER/...`, `YOUR_*`, `example.com`, `main`, nombres de proyectos y rutas de ejemplo. Usa Environments de GitHub protegidos y fija `source.ref` a un SHA completo para producción. Los archivos `docker-compose.yml`, `gateway.yml` y `backup.yml` son ejemplos de configuración para adaptar a los repositorios fuente; el manifiesto identifica el Compose publicado por cada servicio.

El workflow reutilizable se fija a `@main` para facilitar una primera prueba. Para producción, cambia `uses` a un SHA completo de `purpleblue-infra`.

Los manifiestos son la entrada del workflow. `gateway*.yml` se copia a la configuración del repositorio fuente de Gateway mediante `source.config_files`; los perfiles `backup*.yml` se entregan al workflow de backup-sys. Los Compose incluidos son ejemplos de servicio y se deben mantener en el repositorio fuente señalado por `source.repository` (la ruta indicada por `source.compose.file` debe existir allí). El workflow no lee `.env.example`; configura variables y secretos en el GitHub Environment de cada deployment.
