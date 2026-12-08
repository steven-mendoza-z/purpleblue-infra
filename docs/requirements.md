# Requisitos del ecosistema Purpleblue

Este documento reúne los requisitos funcionales y operativos del ecosistema de servicios Purpleblue. Describe las capacidades que la arquitectura debe ofrecer; no implica que todos los servicios o ambientes estén ya desplegados. El estado conocido del catálogo se mantiene en [`services/catalog.yml`](../services/catalog.yml).

## 1. Topologías de despliegue

El ecosistema debe soportar estas tres topologías:

1. **Servicios centrales compartidos:** Purpleblue despliega sus servicios y un Gateway en su ambiente central. Varias plataformas pueden consumirlos mediante dominios, rutas y políticas de acceso.
2. **Copia aislada por plataforma:** el repositorio de una plataforma puede solicitar y desplegar una copia de uno o más servicios Purpleblue y su Gateway en un ambiente propio. Cada plataforma define su configuración en su propio repositorio y puede actualizar sus versiones de manera independiente.
3. **Gateway con servicios Purpleblue y lógica local:** una plataforma puede desplegar su lógica de negocio en su ambiente y conectar esos servicios, junto con los servicios Purpleblue que seleccione, al mismo Gateway y a una red privada común de ese ambiente.

`purpleblue-infra` es responsable de aprovisionar la capacidad base que necesitan las topologías (hosts/nodos, redes, cluster, CNI, ingress y storage). `purpleblue-deploy` es responsable de la selección y el ciclo de vida de las aplicaciones y sus configuraciones. Cada repo consumidor conserva además sus manifiestos, rutas, secretos y lógica local.

## 2. Servicios, selección y versiones

- Mantener un catálogo central de servicios Purpleblue con repositorio de origen, forma de despliegue, upstream, dependencias, datos persistentes y estado de disponibilidad.
- Permitir que cada plataforma seleccione explícitamente uno, varios o todos los servicios que tenga autorizados y configurados para el ambiente.
- Validar las selecciones contra el catálogo y sus dependencias antes de conectarse a infraestructura. Rechazar servicios desconocidos, planificados o dependencias ausentes.
- Permitir combinar servicios Purpleblue seleccionados con servicios locales declarados por la plataforma, sin convertir estos últimos en servicios administrados por Purpleblue.
- Fijar las revisiones desplegadas mediante SHA completo o versión inmutable. Las actualizaciones deben quedar revisables en cambios de configuración.
- Mantener datos, volúmenes, proyectos Compose, secretos y redes de backend separados por plataforma y ambiente.
- No publicar bases de datos en puertos de host. El acceso entre Gateway y servicios debe circular por la red privada correspondiente.
- Permitir que cada workload (Gateway, API, worker y base de datos) tenga placement independiente entre VMs elegibles y escale réplicas lógicas propias. Las réplicas de servicios sin estado pueden compartir o distribuirse entre nodos según una política declarada.
- Tratar réplicas PostgreSQL como una decisión de replicación/HA de la base, separada del número de réplicas de la aplicación. El chart PostgreSQL inicial es de una instancia con PVC persistente y no se escala como un Deployment.

## 3. Gateway, rutas e identidad

- Usar Nginx como entrada TLS compartida por servidor y el Gateway como punto de entrada de API para cada ambiente.
- Mantener rutas del Gateway en el repositorio propietario del ambiente. Validar host, prefijo, métodos, servicio, puerto, ruta, red y política de autenticación antes del despliegue.
- Permitir rutas a servicios Purpleblue seleccionados y a servicios locales declarados explícitamente en el manifiesto de la plataforma.
- Rechazar upstreams sin declarar, alias o puertos incompatibles, conflictos de nombres y servicios fuera de la red privada permitida.
- Conservar los dominios HTTPS públicos para issuer, callback y audiencia; el tráfico interno del Gateway debe usar DNS privado y no volver al proxy público.
- Exigir autenticación y audiencias acordes al contrato de IAM para rutas protegidas. Los secretos de eventos entre Gateway e IAM deben coincidir y mantenerse fuera de los manifiestos.

## 4. Configuración y secretos

- Guardar variables no secretas en manifiestos versionados solo cuando sean necesarias para describir la topología.
- Obtener credenciales, claves privadas y webhooks de GitHub Environments u otro almacén protegido; nunca guardarlos en repositorios ni manifiestos.
- Vincular cada repositorio y ambiente consumidor con una allowlist central de servicios y un GitHub Environment autorizado.
- No permitir que un manifiesto caller amplíe permisos, cambie el proyecto de backup autorizado o redirija el job a otro Environment.
- Aplicar mínimo privilegio a credenciales de despliegue, acceso a repositorios, bases de datos y almacenamiento de backups.
- Aplicar NetworkPolicies de denegación por defecto; autorizar egress a PostgreSQL/Redis externos solo por CIDRs declarados y aprobados en la política central del repo y ambiente.

## 5. Backups y recuperación

- Definir perfiles independientes por servicio y ambiente, con motor, alias de base, conexión o configuración Compose, ruta de Compose, destino y política de retención. Los secretos deben llegar desde configuración protegida.
- Permitir ejecutar backups de un servicio específico o de una selección autorizada. `all` significa todos los servicios configurados en ese ambiente y autorizados para ese repositorio; nunca significa todas las bases de todas las plataformas.
- Ofrecer operaciones programadas, manuales y `pre-deploy`. El job de despliegue debe depender del éxito del backup `pre-deploy` correspondiente.
- Registrar para cada operación manual el iniciador, quién disparó el intento, el ambiente, el ámbito solicitado y resuelto, timestamp, destino, resultado por servicio y enlace al run.
- Permitir que un fallo individual se reporte sin ocultar ni cancelar el resultado de los demás servicios seleccionados.
- Excluir simultaneidad por servicio y ambiente para evitar respaldos o migraciones concurrentes sobre la misma base.
- Alertar cuando fallen ejecuciones programadas o sus timers. Las alertas no deben revelar URLs de webhook, credenciales ni datos de conexión.
- Documentar cómo restaurar una base, validar datos y readiness, restablecer el ambiente y registrar los resultados de simulacros de recuperación, incluidos RTO y RPO.

## 6. Despliegue y operación

- Validar manifiestos, revisiones, secretos requeridos y configuración antes de cambiar recursos del host.
- Hacer que los despliegues central y por plataforma sean repetibles y acotados a los servicios seleccionados.
- Ejecutar readiness después del despliegue y dejar el servicio en estado seguro si una migración o validación falla.
- Mantener aislamiento entre despliegues de plataformas y evitar que una actualización central altere las copias aisladas.
- Proveer procedimientos para instalación inicial, actualización, diagnóstico, backup, restauración y recuperación.
- Conservar registros de las operaciones manuales de acuerdo con la retención configurada en el proveedor CI/CD.

## Estado actual conocido

- **IAM:** aparece como disponible en el catálogo; tiene despliegue central y action reutilizable para copias por plataforma.
- **ERP:** permanece planificado en el catálogo porque aún no hay un artefacto/workflow de despliegue consumible.
- **Despliegue activo:** `purpleblue-deploy` aplica arquitectura 1 en un solo servidor, una instancia por servicio y sin réplicas.
- **Infraestructura Kubernetes:** el objetivo de `purpleblue-infra` es aprovisionar el cluster, nodos, CNI, ingress y storage para permitir topologías single-host o multi-host y placement/escalado por workload.
- **Kubernetes de workloads:** los charts/workflows de despliegue y backup que aparecen en este workspace son un prototipo; pertenecen al ciclo de vida de aplicaciones de `purpleblue-deploy` y deben trasladarse/revisarse allí antes de activar un despliegue Kubernetes. No cambian el despliegue actual ni significan que la infraestructura de cluster esté aprovisionada.
- **Topología 3:** el modelo de manifiestos y validación de rutas admite servicios locales detrás del Gateway. El ciclo de vida y despliegue de esos servicios pertenece al repositorio de cada plataforma.

## Criterios de aceptación del ecosistema

1. Un consumidor puede desplegar solo IAM, solo otro servicio disponible, una selección explícita o todos los servicios autorizados de su ambiente.
2. Cambiar o desplegar una plataforma no modifica recursos, datos o secretos de otra plataforma ni del ambiente central.
3. Una ruta del Gateway solo puede alcanzar un servicio declarado y validado, ya sea Purpleblue seleccionado o local de la plataforma.
4. Un despliegue con `pre-deploy` no empieza si el backup de su servicio falla.
5. Una operación manual deja evidencia del actor, ámbito y resultado de cada servicio; el fallo de un servicio no borra resultados de los demás.
6. Un fallo del timer produce una alerta operativa sin divulgar secretos.
7. Un simulacro de restore demuestra recuperación de una instancia aislada y deja RTO/RPO registrados.
8. Dos réplicas IAM pueden distribuirse en dos VMs o co-localizarse según la política declarada, independientemente del placement del endpoint PostgreSQL; el volumen de datos conserva su estrategia de persistencia/replicación propia.
