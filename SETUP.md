# SETUP: desplegar el ecosistema Purpleblue

Esta guía define la base de infraestructura para las tres topologías. `purpleblue-infra` prepara hosts/cluster, red, CNI, ingress y almacenamiento; `purpleblue-deploy` conserva el despliegue de aplicaciones. Hoy `purpleblue-deploy` aplica arquitectura 1 en un solo servidor, con una instancia por servicio y sin réplicas. Kubernetes en este repo describe la capacidad futura multi-host; no cambia ese despliegue activo ni habilita réplicas por sí solo.

## Preparación común

Antes de elegir topología:

1. Confirma qué servidor y dominios atenderán el ambiente, qué servicios estarán disponibles y qué repositorio será dueño de cada configuración.
2. Usa SHAs completos e inmutables para las revisiones de IAM y Gateway. No despliegues referencias de ejemplo `SET_FULL_40_CHARACTER_*`.
3. Mantén secretos en GitHub Environments o en otro almacén protegido. Los manifiestos solo contienen configuración no secreta.
4. Configura redes, proyectos Compose, almacenamiento y nombres de ambiente aislados. No compartas bases de datos, volúmenes, secretos ni redes backend entre plataformas.
5. Configura backup y restore para cada base antes de depender de ella en producción. El primer `pre-deploy` de IAM omite el backup solo cuando no existe el volumen PostgreSQL ni una instalación previa de backup-sys; después de crear la base, `purpleblue-deploy` exige un backup inicial.

## Infraestructura Kubernetes para las tres topologías

`purpleblue-infra` prepara un cluster Kubernetes sobre VMs existentes. Kubernetes permite que `purpleblue-deploy` y los repos consumidores elijan después el placement y el número de réplicas de cada workload: juntos en un nodo, separados en varios o cualquier combinación intermedia. Este bootstrap no instala IAM, ERP, Gateway ni aplicaciones de las plataformas.

### Qué prepara el bootstrap de infraestructura

1. Ejecuta [`ansible/README.md`](ansible/README.md) contra VMs Ubuntu/Debian ya creadas. Instala K3s con un control plane y cero o más agentes, conserva NetworkPolicy, configura Traefik Ingress/ServiceLB y añade Longhorn.
2. La plantilla de inventario asigna labels por nodo. Usa labels compartidos si los workloads deben poder co-localizarse, o pools separados para placement distinto. Los despliegues de aplicaciones definirán luego sus `nodeSelector`, spread/affinity y réplicas.
3. Longhorn proporciona StorageClass `longhorn`, PVC RWO/RWX y réplicas de datos/sistema configurables. Réplicas co-localizadas dan escalado lógico, no redundancia física; para tolerancia a fallos se necesitan discos y dominios de fallo distintos. Verifica el bloqueo `flock` entre nodos y un restore drill antes de producción.
4. El playbook configura hosts existentes, no crea VMs, subredes, firewall, IP pública ni balanceador cloud. Esos recursos requieren elegir un proveedor y siguen pendientes.

### Entrega al repo de despliegue

1. `purpleblue-infra` entrega el cluster base, nodos etiquetados, ingress y storage. El aprovisionamiento automatizado de namespaces y accesos de workloads aún no está incluido en el playbook.
2. Cuando se decida migrar aplicaciones a Kubernetes, `purpleblue-deploy` creará los namespaces/RBAC requeridos y recibirá credenciales namespaced mediante un canal protegido. Nunca se entrega ni almacena el kubeconfig administrador en el repo consumidor.
3. `purpleblue-deploy` conserva por ahora la arquitectura 1 en un servidor con una instancia por servicio y sin réplicas. Preparar este cluster no activa Kubernetes como destino ni cambia el workflow actual.
4. En una futura migración, los repos de despliegue/plataforma serán dueños de la selección de servicios, imágenes, réplicas, placement, rutas, secretos runtime y política de backup. No se deben activar los workflows/prototipos de workloads que hoy están en `purpleblue-infra` sin trasladarlos y revisarlos primero.

### Estado de los artefactos de workloads Kubernetes

Los archivos `kubernetes/`, `deploy-kubernetes.yml`, `deploy-central-kubernetes.yml` y `backup-kubernetes.yml` en este repo son prototipos heredados de la exploración de Kubernetes. No los ejecuta el bootstrap Ansible, no representan el despliegue activo de `purpleblue-deploy` y requieren traslado/revisión antes de uso. Se mantienen aquí como referencia durante la preparación de la infraestructura.

> Desde aquí, las secciones de backup/restore y las guías de arquitecturas describen el modelo de despliegue de aplicaciones heredado. No son procedimientos del bootstrap de `purpleblue-infra`; deben trasladarse y validarse en `purpleblue-deploy` o en el repo dueño de cada plataforma.

### Operación, backup y restore

Los detalles siguientes de jobs, backups, restores y despliegues son documentación heredada de workloads. No son ejecutados ni configurados por el bootstrap Ansible descrito arriba. El repo dueño de las aplicaciones debe trasladarlos y revisarlos antes de adoptar Kubernetes.

## Arquitectura 1: Purpleblue central para varias plataformas

**Qué es:** Purpleblue mantiene una instalación central de sus servicios y un Gateway. Varias plataformas llegan a esta instalación por las rutas y políticas configuradas en el Gateway.

**Operación de aplicaciones, documentada en `purpleblue-deploy`.** Para la arquitectura 1 prepara primero la VM con [`ansible/README.md`](ansible/README.md) y `ansible/compose-host.yml`. Infra instala Docker/Compose y crea la cuenta de despliegue; deploy valida manifiestos y llama los workflows de IAM, backup-sys y Gateway. La VM, DNS y reglas del firewall del proveedor siguen siendo externas porque no se ha elegido proveedor.

## Arquitectura 2: copia aislada para una plataforma

**Qué es:** la plataforma mantiene su propio repositorio, host/ambiente, Gateway y copias de los servicios Purpleblue que elija. El equipo de Purpleblue publica acciones/workflows reutilizables; el repo de la plataforma decide cuáles llamar y cuándo.

**Actualmente no hay un workflow genérico que cree el repo caller por ti.** IAM tiene una action reutilizable; Gateway tiene un workflow reusable. La plataforma debe componer las llamadas en su workflow de despliegue.

### Pasos

1. En el repo de la plataforma, crea `purpleblue/services.yml` con `platform_id`, `environment`, `gateway.project_id`, SHAs inmutables y una lista explícita `services`. Crea también `purpleblue/routes.yml` con los dominios y rutas de esa instancia. Usa como ejemplos la sección “Configuración por plataforma” del [README](README.md).
2. Selecciona solo servicios `available` del catálogo. Hoy eso permite IAM; ERP sigue planificado.
3. En `backup/authorizations.yml` de `purpleblue-services`, autoriza el repositorio de la plataforma, su ambiente, los IDs permitidos, el proyecto/configuración de backup central y el GitHub Environment que entregará secretos. La allowlist central es obligatoria; el manifiesto caller no la puede ampliar.
4. En el repo caller, crea un GitHub Environment propio (por ejemplo `agronet-production`) con secretos y variables de la instancia: host y llave SSH, conocidos SSH, configuración de IAM, acceso de solo lectura a su repositorio fuente, almacenamiento de backups y webhook de alertas.
5. Implementa el workflow caller: valida los manifiestos, llama el backup reusable con `operation: pre-deploy` para cada servicio seleccionado, espera su éxito y luego invoca la action de despliegue de IAM. Después llama el workflow de Gateway con las rutas del caller. Fija las referencias de workflows/actions en SHAs publicados.
6. Prepara en el host de la plataforma un proyecto Compose y una red backend `internal` exclusivos. La instancia IAM necesita PostgreSQL, persistencia, configuración protegida y un prefijo de backup propio.
7. Instala las unidades systemd de backup por instancia, habilita el timer y el notificador, y confirma que el restore se puede realizar en un ambiente aislado.
8. Para operar backups manuales, el caller puede exponer `workflow_dispatch` y pasar `selection` con un ID o una selección autorizada. `all` queda limitado a los objetivos configurados en ese ambiente y autorizados para ese repo.

El ejemplo del job `pre-deploy` y los inputs de IAM están en [docs/deployment.md](docs/deployment.md). Para un primer bootstrap sin un objetivo preexistente de backup, prepara inicialmente el host/configuración de backup; el flujo documentado aplica a despliegues posteriores con backup previo obligatorio.

## Arquitectura 3: Gateway compartido con lógica local

**Qué es:** es la arquitectura 2 más los servicios de negocio propios de la plataforma conectados al mismo Gateway y a la red backend privada de esa instancia. La plataforma sigue siendo dueña de esas apps y de sus datos.

### Pasos

1. Realiza primero los pasos de la arquitectura 2 para crear el ambiente aislado, Gateway y servicios Purpleblue seleccionados.
2. En `purpleblue/services.yml`, declara cada app local en `platform_services` con su alias/servicio y puerto. No agregues esas apps al catálogo Purpleblue.
3. En `purpleblue/routes.yml`, agrega sus rutas con `network: backend`, host, prefijo, métodos y política de autenticación/audiencia. El alias DNS debe ser el que publica el contenedor local en la red.
4. En el workflow de la plataforma, crea o reutiliza una red Docker `internal` por ambiente. Conecta a esa red el Gateway, los servicios Purpleblue y cada app local.
5. Despliega las apps locales desde el propio repo de la plataforma: build/publicación de imagen, Compose, secretos, readiness, migraciones y rollback siguen siendo responsabilidad de ese repo.
6. Ejecuta `scripts/validate_selection.py` con el catálogo y ambos manifiestos antes de tocar recursos del host. La validación rechaza rutas a servicios no seleccionados o alias/puertos/redes no declarados.
7. Configura backup y restore para las bases de las apps locales desde el repo/plataforma que las opera. El workflow de Purpleblue solo autoriza objetivos enumerados en `backup/authorizations.yml`; no autoriza automáticamente bases privadas locales de una plataforma.

El modelo de manifiestos y la validación de rutas admiten esta topología. **El despliegue de las apps locales y su integración al workflow aún debe implementarlo cada plataforma.**

## Capacidad implementada en `purpleblue-infra`

| Capacidad | Estado actual |
| --- | --- |
| Host Docker Compose | Playbook Ansible para una VM Ubuntu/Debian existente; instala versiones exactas declaradas de Docker/Compose y prepara la cuenta de despliegue. |
| Cluster Kubernetes | Playbook Ansible para preparar VMs existentes Ubuntu/Debian con un control plane K3s y nodos agente opcionales. |
| Networking de cluster | Traefik/ServiceLB y controlador NetworkPolicy empaquetados con K3s. |
| Storage | Longhorn con StorageClass por defecto y réplicas de datos/componentes configurables. |
| Creación de recursos cloud | Pendiente de elegir proveedor; VMs, red, firewall e IP/load balancer no los crea este repo. |
| Despliegue de aplicaciones | No lo realiza este repo. `purpleblue-deploy` declara y coordina el despliegue activo en un servidor y sin réplicas. |

## Documentación relacionada

- [Requisitos del ecosistema](docs/requirements.md)
- [Arquitectura](docs/architecture.md)
- [Despliegue central y configuración de secrets](docs/deployment.md)
- [Runbook de backup/restore de IAM](../iam-service/ops/backup/restore-runbook.md)
