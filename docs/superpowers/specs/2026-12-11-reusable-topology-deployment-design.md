# Diseño: workflow reusable para topologías Purpleblue

**Estado:** aprobado por el usuario; implementación lista para revisión  
**Fecha:** 2026-12-11

## Objetivo

`purpleblue-infra` expondrá un workflow reusable de GitHub Actions que permita a `purpleblue-deploy` y a otros repos declarar una topología en un YAML versionado y preparar las VMs existentes para desplegarla. El workflow orquestará la infraestructura de host, los servicios Purpleblue seleccionados y, en topologías 2 y 3, los servicios de lógica de negocio del consumidor.

La primera entrega no creará VMs, redes cloud, firewalls ni balanceadores. El proveedor cloud no está elegido. Usará las VMs e inventario que proporcione cada ambiente protegido de GitHub.

## Topologías

El manifiesto expresa la topología de la plataforma consumidora:

1. **Central:** una instalación compartida de servicios Purpleblue. `purpleblue-deploy` declara este caso en `purpleblue-deploy.yml`.
2. **Copia aislada más ambiente de negocio:** un ambiente independiente que replica los servicios Purpleblue necesarios con sus propias variables, secretos, datos y destino de backups; además, un segundo ambiente completamente separado para la lógica de negocio, también con configuración, secretos, datos y destino de backups propios, su propio Gateway y backup-sys.
3. **Gateway integrado:** un ambiente donde los servicios Purpleblue seleccionados y los servicios locales de lógica de negocio comparten Gateway y red privada. Los backups cubren los servicios de datos declarados en ese ambiente.

Los ambientes, proyectos Compose, redes, rutas de configuración y datos de una plataforma no pueden colisionar con los de otra. El caso 2 declara dos despliegues lógicos con IDs distintos para hacer explícita la separación. El Gateway del ambiente de negocio sirve a la lógica de negocio declarada allí; no comparte el Gateway de la copia Purpleblue.

## Contrato YAML

Cada repo mantiene un manifiesto legible en la raíz, siguiendo el estilo de `purpleblue-deploy.yml`. Un bloque `infrastructure` selecciona `topology: 1|2|3`, el runtime soportado y los hosts/roles necesarios. La sección de servicios declara, por servicio, origen, versión, método de construcción/despliegue, configuración no secreta y backup cuando corresponda. Una versión mutable como `latest` se resuelve a un SHA de origen o digest OCI antes de comparar y desplegar; el estado conserva esa identidad inmutable. Los valores privados no aparecen en el manifiesto.

Los servicios propios se declaran en el repo consumidor; `purpleblue-infra` valida el contrato y ejecuta su despliegue sin apropiarse de su código. Los servicios Purpleblue se seleccionan desde el catálogo autorizado y usan los adaptadores de despliegue que publique cada repo de servicio. Las rutas Gateway solo podrán apuntar a servicios seleccionados/declarados.

El esquema mantiene separado el inventario operativo (hosts, direcciones y credenciales) del manifiesto versionado. Los inventarios, variables y secretos de despliegue viven en GitHub Environments protegidos de `purpleblue-infra`, uno por deployment autorizado. Ningún secreto ni kubeconfig se escribe en Git o en los resúmenes de Actions.

## Workflow reusable

El workflow de `purpleblue-infra` acepta como mínimo ruta del manifiesto, un `deployment_id` y opciones explícitas `refresh`/`rebuild`. Hace checkout del manifiesto del caller y de la revisión fijada de `purpleblue-infra`, valida el YAML, la topología, las versiones, los servicios, las rutas y los perfiles de backup antes de conectarse a hosts.

La autorización central, versionada en `purpleblue-infra`, vincula el `github.repository` que invoca el workflow con IDs permitidos, el GitHub Environment exacto, perfil de host, topologías y servicios autorizados. La validación compara esa autorización con los valores solicitados en el YAML y rechaza entradas que amplíen el acceso. El caller proporciona el manifiesto, `deployment_id` y flags `refresh`/`rebuild`. Si `purpleblue-infra` es privado, el caller pasa solamente un token de lectura de repositorio para cargar el workflow, validador y autorización. El job reusable selecciona el Environment emitido por la autorización y resuelve variables/secretos runtime desde ese Environment. Se valida antes de ejecutar los jobs protegidos y antes de abrir SSH.

Después prepara solo los hosts requeridos para el runtime declarado, crea los límites de aislamiento (proyectos, rutas, redes y directorios por plataforma/ambiente) y llama los adaptadores de los servicios seleccionados. Los errores de validación detienen el proceso antes de modificar hosts.

La primera versión usa Docker Compose, que es el runtime activo del caso 1 y permite desplegar las topologías en hosts existentes. El bootstrap K3s actual permanece como camino futuro separado; no se migra a Kubernetes ni se habilita HA como efecto de este cambio.

## Versiones, build y refresh

Cada servicio declara un tipo de artefacto. Si es `build`, declara repo/checkout, referencia de origen que se resuelve a SHA completo, contexto y Dockerfile; el tag inmutable resultante se deriva del repo y SHA. Si es `image`, declara una referencia OCI, que se resuelve a digest antes de comparar, y no se ejecuta build. El despliegue registra por servicio y ambiente el SHA/tag y digest de imagen aplicado.

- Por defecto, si la versión resuelta y el digest aplicado coinciden, el servicio no se reconstruye ni se vuelve a desplegar. Un alias mutable se vuelve a resolver en cada ejecución para detectar si ahora señala a otro artefacto.
- Si cambia la versión, el workflow construye o descarga el artefacto y lo despliega.
- Si el artefacto es `build` y el tag derivado del SHA no existe en el host/registro seleccionado, el workflow lo construye una vez y conserva el digest resultante. En los reintentos del mismo SHA reutiliza ese artefacto. Los artefactos `image` solo se descargan por digest.
- `refresh: true` es una operación explícita que re-aplica la configuración runtime actual desde GitHub Environment y reinicia el servicio aunque la versión no haya cambiado; no reconstruye la imagen.
- `rebuild: true` reconstruye un servicio tipo `build` aunque el SHA sea el mismo y vuelve a desplegar el nuevo digest. Es la opción para variables usadas durante el build. `rebuild` implica refresh; no modifica imágenes de tipo `image`.
- La salida del workflow informa por servicio si omitió, reconstruyó, desplegó o refrescó, sin imprimir valores secretos.

La versión del código no sustituye una versión de configuración: solo `refresh` aplica cambios runtime sin cambiar la imagen. Las credenciales y valores de entorno se inyectan en el host con permisos restrictivos. Un deploy ordinario no intenta detectar cambios de secretos; el operador activa `refresh` explícitamente.

## Backups

Los perfiles de backup son parte de la declaración de cada ambiente y los administra el repositorio que opera ese servicio. El workflow verifica la autorización del repo/ambiente y ejecuta backup `pre-deploy` para servicios stateful antes de cambiar su versión o refrescar runtime. Las dos instalaciones del caso 2 tienen identidades, credenciales y destinos de backup separados. En el ambiente de negocio del caso 2 y en el caso 3, backup-sys incluye solo los perfiles explícitos de las bases declaradas por el consumidor.

Los secretos de bases y storage llegan de GitHub Environments; los manifiestos solo contienen rutas/configuración no secreta y referencias a los nombres de secretos esperados.

## Estado y errores

El estado de cada servicio se almacena junto al despliegue, separado por repo/plataforma/ambiente/servicio. Cada operación registra versión solicitada, digest, estado (`pending`, `backed-up`, `built`, `deployed`, `ready` o `failed`) y run ID, nunca secretos. El estado final de versión solo cambia tras readiness exitosa. Si el estado falta o no se puede leer, el workflow no asume que la versión está activa: verifica el artefacto y ejecuta despliegue/readiness.

Los servicios se procesan según el grafo de dependencias validado. Si falla un servicio, no se ejecutan sus dependientes; otros servicios independientes pueden continuar y se informa el resultado individual. Un reintento retoma desde los estados confirmados: reutiliza builds identificados por SHA/digest, no repite un deploy ya `ready` con versión idéntica y vuelve a ejecutar el backup si el deploy previo falló, usando un ID de operación para evitar confundirlo con otro cambio. El workflow no realiza rollback automático; conserva la release previa y deja el servicio fallido fuera de readiness hasta un retry o una operación de recuperación explícita.

Los despliegues concurrentes del mismo repo y ambiente se serializan con un grupo de concurrencia estable. No se elimina ni sobrescribe un ambiente con identidad distinta por un cambio de YAML; las operaciones destructivas requieren una operación explícita y quedan fuera del camino normal de deploy.

## Criterios de aceptación

1. El manifiesto de `purpleblue-deploy` valida como topología 1 y selecciona el host Compose vigente.
2. Otro repo puede describir una copia aislada (topología 2) y un segundo ambiente propio con Gateway y backup-sys, sin colisión de rutas, proyectos o datos.
3. Otro repo puede describir topología 3 y conectar servicios locales y Purpleblue al mismo Gateway/red privada.
4. El workflow reusable valida todos los manifiestos y permisos antes de abrir SSH o cambiar recursos.
5. La primera ejecución despliega la versión declarada; una ejecución repetida con igual versión omite build/deploy por defecto.
6. `refresh` re-aplica configuración runtime y reinicia sin rebuild; `rebuild` reconstruye servicios tipo `build` aunque no cambie el SHA.
7. Los backups `pre-deploy` se completan antes de actualizar servicios stateful y cada ambiente conserva un destino aislado.
8. Secretos, claves privadas y kubeconfigs no aparecen en Git, logs ni resúmenes de Actions.
9. El flujo configura VMs existentes y no afirma crear recursos cloud.

## Fuera de alcance

- Aprovisionar recursos de un proveedor cloud.
- Migrar el caso 1 de Compose a Kubernetes.
- HA de plano de control, PostgreSQL o almacenamiento.
- Descubrir automáticamente secretos o variables de runtime del código fuente.
- Ejecutar actualizaciones o reconstrucciones de servicios que no estén declarados en el YAML.

## Nota sobre GitHub Environments

El job que invoca un reusable workflow no declara `environment`. El workflow reusable declara el GitHub Environment del consumidor en sus jobs protegidos, usando únicamente el valor que emitió la autorización central después de validar el repo y el manifiesto. Los valores runtime no se pasan como inputs del caller ni se usa `secrets: inherit`; el job protegido los resuelve por nombre desde el Environment. El token de lectura de `purpleblue-infra` es la única credencial que el caller debe pasar para cargar el código centralizado. La protección/aprobación del Environment ocurre antes del primer acceso a hosts. No se copia ningún secreto a outputs, artifacts ni al estado de versión.
