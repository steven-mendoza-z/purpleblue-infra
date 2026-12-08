# Diseño: orquestación Kubernetes multi-VM para Purpleblue

**Estado:** aprobado por el usuario para continuar con revisión de especificación  
**Fecha:** 2026-12-07

## Contexto

Los repositorios despliegan hoy con Docker Compose sobre un solo host por servicio. IAM recibe un `deploy_host`, Gateway recibe otro, Nginx se despliega junto a Gateway, los upstreams de aplicación se resuelven por DNS de una red Docker local y cada workflow levanta una instancia. El Compose de Gateway fija un `container_name`, por lo que tampoco se escala mediante `docker compose --scale`.

El objetivo es permitir cualquier combinación de ubicación de servicios entre VMs y configurar varias réplicas de aplicación, ya sea co-localizadas en una VM o repartidas entre varias VMs. Debe funcionar para las tres topologías Purpleblue: central, copia aislada por plataforma, y Gateway de plataforma compartido con aplicaciones locales.

## Objetivos

- Ejecutar cualquier servicio compatible como workload en cualquier nodo elegible del cluster.
- Declarar réplicas y reglas de colocación por servicio y ambiente.
- Permitir co-localizar réplicas en un nodo, repartirlas entre nodos o restringirlas a un pool mediante labels.
- Dar DNS estable y balanceo interno entre réplicas mediante Services de Kubernetes.
- Mantener aislamiento por plataforma y ambiente, con namespaces, RBAC, cuotas y NetworkPolicies.
- Conservar selección explícita de servicios, allowlists centrales, secretos protegidos y gates `pre-deploy`.
- Desplegar Gateway con réplicas configurables y utilizar el Ingress Controller que aprovisione `purpleblue-infra` como entrada TLS del cluster.
- No escalar una base de datos con réplicas de aplicación ni fingir alta disponibilidad cuando no existe replicación de estado.

## Fuera de alcance de la primera entrega

- Migración automática de datos y volúmenes Compose a Kubernetes.
- HA automática para PostgreSQL, Redis, almacenamiento o el plano de control K3s. Deben elegirse componentes y garantías de recuperación en una fase aparte.
- Autoscaling por CPU/requests; la primera versión usa un número declarativo de réplicas.
- Crear infraestructura de VM o balanceadores de nube. El cluster y su entrada externa se aprovisionan como prerrequisito.
- Hacer que cualquier servicio stateful sea activo-activo por el solo hecho de incrementar `replicas`.

## Arquitectura propuesta

### Cluster, colocación y namespaces

K3s es la distribución Kubernetes recomendada para los clusters de Purpleblue. Cada cluster tiene un plano de control y uno o más nodos worker que pueden ser VMs. El operador registra nodos y les asigna labels de capacidad/ubicación, por ejemplo `purpleblue.io/pool=general` o `purpleblue.io/zone=zone-a`.

El workflow despliega en un namespace por ambiente e identidad, por ejemplo `purpleblue-production` o `agronet-production`. RBAC, ResourceQuota, LimitRange, Secrets y NetworkPolicies quedan dentro del namespace. Un cluster compartido con namespaces aislados es el valor predeterminado; una plataforma que exija aislamiento de control-plane usa un cluster dedicado con el mismo contrato de despliegue.

El manifiesto del ambiente conserva la lista explícita de servicios y añade configuración de workload únicamente para servicios seleccionados. Borrador del contrato:

```yaml
services:
  - iam
  - gateway
workloads:
  iam:
    replicas: 2
    placement:
      mode: spread
      node_selector:
        purpleblue.io/pool: application
  gateway:
    replicas: 2
    placement:
      mode: colocate
      node_selector:
        purpleblue.io/pool: edge
datastores:
  iam-postgresql:
    mode: external
    host: db.purpleblue.internal
    port: 5432
```

`spread` usa `topologySpreadConstraints` con `topologyKey: kubernetes.io/hostname`, `maxSkew: 1` y `whenUnsatisfiable: DoNotSchedule`. `min_domains` (número mínimo de nodos distintos) define cuántas VMs elegibles requiere la política. El validador exige `1 <= min_domains <= replicas` y comprueba que existan al menos `min_domains` nodos elegibles tras aplicar `node_selector` y las reglas de scheduling configuradas; un nodo elegible es un nodo registrado y schedulable que satisface esos filtros. Si la validación falla, el despliegue se rechaza antes de aplicar cambios. Si luego falta capacidad, las réplicas que no cumplan la política quedan `Pending` y el rollout falla por timeout. No se concentra silenciosamente el servicio en menos nodos.

`colocate` usa `podAffinity` requerida por hostname para que las réplicas del servicio compartan un mismo nodo elegible. Si no hay nodo con capacidad suficiente, las réplicas quedan `Pending` y el rollout falla por timeout; no se cambia automáticamente a `spread`. El manifiesto debe poder declarar labels/selector de workload estables que identifiquen el grupo de réplicas.

`node_selector` solo referencia labels administrados del cluster, no nombres arbitrarios de VM del caller. El validador rechaza configuración de workloads para servicios ausentes/no autorizados, réplicas fuera de límites, pools no permitidos y combinaciones incompatibles con el perfil del servicio. El workflow informa las restricciones no satisfechas y deja la carga sin readiness, sin anunciarla al Gateway.

Los datastores tienen identidad y colocación independientes de los Deployments de aplicación. Pueden ser PostgreSQL externo en otra VM o un StatefulSet instalado con el chart de base de datos en un pool/nodo seleccionado y PVC duradero. La base queda fuera del contador de réplicas de la aplicación. El chart PostgreSQL inicial es deliberadamente de una instancia; HA o réplicas de lectura requieren replicación y promoción PostgreSQL específicas, no aumentar `StatefulSet.replicas`.

### Servicios, Gateway e ingreso

Cada servicio empaqueta sus recursos Kubernetes en un Helm chart versionado junto con su código, o publica un chart OCI inmutable. `purpleblue-services` mantiene catálogo, allowlists, contrato de selección y workflows; no duplica los manifiestos específicos de cada plataforma.

Cada Deployment tiene probes, límites/requests y estrategia rolling. Un Service `ClusterIP` brinda DNS estable y balancea a pods listos. Gateway usa un Service propio; sus réplicas se escalan sin cambiar rutas. Las aplicaciones locales de topología 3 publican Services en el namespace de la plataforma y el manifiesto declara sus IDs, charts/refs y rutas.

El Ingress Controller del cluster (Traefik integrado en K3s por defecto) es la entrada de red del cluster y no sustituye el Nginx que forma parte del Gateway Purpleblue. El operador proporciona la IP/DNS pública y, en multi-host, un balanceador o mecanismo equivalente. Ingress enruta al Gateway Service. El Gateway conserva rutas, autenticación y políticas API; sus upstreams usan DNS de Kubernetes, no redes Docker.

IAM local usa el DNS privado del Service IAM para API y JWKS. IAM remoto continúa siendo una opción cuando un Gateway debe consumir la instancia central por HTTPS.

### IAM, datos y migraciones

IAM web es un Deployment escalable y sin estado local entre pods: todos los pods de una instancia comparten configuración, claves y una base PostgreSQL común. El chart no crea un PostgreSQL independiente por réplica.

IAM puede escalar a varias réplicas de aplicación aunque PostgreSQL tenga una sola instancia: todas las réplicas comparten la misma base y el mismo estado, y la HA de la base no es requisito para aumentar `iam.replicas`. Esto escala la capa IAM, no la capacidad ni la disponibilidad de PostgreSQL; la base puede seguir siendo un punto único de fallo y de saturación. Antes de producción se deben dimensionar las conexiones/capacidad de PostgreSQL para el máximo de pods IAM y documentar esa disponibilidad. El primer perfil de producción debe consumir PostgreSQL administrado, un PostgreSQL desplegado por un operador o el chart de una instancia con PVC duradero y recuperación documentada. Un StatefulSet PostgreSQL de una réplica en almacenamiento local no se presenta como HA ni puede moverse entre VMs sin estrategia de almacenamiento. Para ofrecer HA de datos se debe elegir proveedor/clase CSI y resolver la estrategia de PostgreSQL en una fase aparte.

Las migraciones se ejecutan en un Job único versionado, después de un backup exitoso y antes del rollout. Un lock de ambiente/base impide dos migraciones o backups simultáneos. La app debe pasar readiness antes de recibir tráfico. Deben configurarse `maxUnavailable`, `maxSurge` y PodDisruptionBudget compatibles con el número de réplicas.

Redis para Gateway también se define explícitamente como servicio externo o workload con persistencia/HA. El parámetro `redis_durable_replicas` actual expresa confirmaciones de Redis; no cuenta réplicas de Gateway.

### Backups y operaciones

La allowlist central conserva el vínculo repo/ambiente/servicios y el significado limitado de `all`. En Kubernetes, cada workload seleccionado declara un perfil de backup no secreto; la contraseña PostgreSQL y credenciales de almacenamiento llegan desde un Secret del namespace. Los perfiles TCP apuntan al endpoint/Service de su base y los manifiestos nunca guardan credenciales.

Los backups programados se ejecutan como Kubernetes CronJobs por objetivo. Una operación manual crea Jobs acotados al namespace/servicio autorizado y registra actor, ámbito solicitado/resuelto, hora, destino y resultados. `pre-deploy` ejecuta el Job de backup y el rollout depende de su éxito. CronJobs y Jobs de backup comparten el archivo lock del perfil en un PVC `ReadWriteMany`; el CSI seleccionado debe proporcionar locking `flock` entre nodos. Los Jobs usan `backoffLimit`, `activeDeadlineSeconds` y concurrencia `Forbid` para ejecuciones del CronJob. Alertas de fallo llegan al webhook protegido sin registrar su URL.

El restore sigue siendo una operación explícita, con confirmación del objetivo, un procedimiento no productivo, verificación de readiness/datos y registro de RTO/RPO. Los PVC y la política de snapshots deben corresponder a la clase de almacenamiento elegida; las copias en R2 siguen siendo independientes del almacenamiento del cluster.

### CI/CD y seguridad

Los workflows centrales y callers validan el manifiesto antes de aplicar charts. El acceso al cluster se limita a una identidad de despliegue de mínimo privilegio (preferiblemente OIDC/workload identity o un ServiceAccount de CI con permisos por namespace); no se distribuye kubeconfig de administrador. Los charts e imágenes se fijan por digest/revisión inmutable.

Se aplican NetworkPolicies de deny-by-default con aperturas explícitas: Ingress a Gateway; Gateway a servicios y dependencias requeridas; IAM a PostgreSQL/Redis y egress permitido. Secrets provienen de GitHub Environments y se entregan al cluster con una integración protegida; no se guardan en Git ni se imprimen en pipelines.

El despliegue usa rollout status, readiness y rollback de versión. Un fallo de backup bloquea el rollout; un fallo de readiness mantiene el rollout fallido y no anuncia pods no listos. Las migraciones destructivas necesitan una estrategia expand/contract y un restore verificado; el rollback del Deployment no revierte el esquema.

## Aplicación a las tres topologías

1. **Central:** namespace de Purpleblue central; IAM, Gateway y servicios seleccionados en un cluster que puede contener varias VMs. Las plataformas consumen Gateway central.
2. **Por plataforma:** namespace propio por plataforma/ambiente en un cluster compartido, o cluster dedicado. La plataforma selecciona servicios y réplicas; políticas y recursos quedan aislados.
3. **Gateway con lógica local:** servicios Purpleblue y apps de negocio de la plataforma dentro del mismo namespace/red lógica de Kubernetes. El Gateway sirve ambos tipos de Service. La plataforma conserva propiedad del ciclo de vida y backup de su lógica local.

## Secuencia de implementación

1. **Fundación Kubernetes (`purpleblue-infra`):** aprovisionar VMs/nodos, instalar K3s, CNI, clase CSI, entrada externa, Ingress Controller, namespaces base, RBAC común y credenciales namespaced para CI.
2. **Empaquetado de servicios:** crear charts de Gateway e IAM, readiness/requests/limits, Services internos, selección de réplica y placement; externalizar PostgreSQL y Redis según el perfil aprobado.
3. **Workflows y manifiestos:** extender catálogo/selección, validador, allowlist, central deployment y ejemplo caller para aplicar charts por namespace, con `pre-deploy` bloqueante.
4. **Backups/restore:** implementar CronJobs/Jobs sobre perfiles autorizados, auditoría, alertas y runbook de recuperación en K3s.
5. **Topología 3 y adopción:** permitir charts de apps locales y migrar primero un ambiente de prueba, luego central y finalmente consumidores.

## Criterios de aceptación

1. Con dos pods de Gateway y dos de IAM, ambos Services enrutan solamente a pods listos.
2. `colocate` programa las réplicas en un solo hostname; si la capacidad del nodo no alcanza, no las dispersa y el rollout falla.
3. `spread` valida `min_domains <= replicas` y cuenta nodos schedulable que cumplen los selectores antes del despliegue; rechaza una configuración imposible y, si la capacidad se pierde durante el rollout, deja réplicas pendientes y falla sin relajar la política.
4. Desplegar IAM/Gateway en un namespace no afecta pods, Secrets, rutas ni datos de otro namespace.
5. Se pueden mezclar servicios Purpleblue y servicios locales detrás del mismo Gateway en la topología 3.
6. Un backup fallido bloquea el Job de migración/rollout; la falla de un servicio no oculta el resultado de otros Jobs seleccionados.
7. Un Pod puede moverse de VM sin perder la base de datos ni secretos; esto se demuestra con la clase CSI/DB elegida y no depende de almacenamiento local del Pod.
8. Restore drill y rollout/migration drill registran sus resultados; se documentan RTO/RPO y el modo de recuperación del cluster.
9. IAM puede desplegar varias réplicas contra una única PostgreSQL compartida sin crear bases por Pod; manifiestos y documentación dejan explícito si esa base carece de HA y configuran límites de conexiones compatibles con el máximo de réplicas.

## Decisiones pendientes para el plan

- Sistema operativo, versión y topología de control-plane K3s.
- CNI y backend de LoadBalancer/Ingress para VMs disponibles.
- Proveedor/clase CSI y estrategia PostgreSQL/Redis de producción.
- Identidad de CI para aplicar Helm por namespace y almacén de Secrets del cluster.
- Límite de réplicas, requests/limits y nodos/pools permitidos por servicio/ambiente.
- Política de migración de los datos y volúmenes actuales de IAM.
