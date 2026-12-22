# GoChato Digital Twins

GoChato explora cómo convertir la experiencia de profesionales en asistentes de IA para pequeñas empresas. El primer caso de uso ayuda a una tienda online a pasar de su diagnóstico comercial a un plan de campañas en Meta Ads revisado por una experta.

## Demo interactiva

| Rol | Qué puedes probar |
| --- | --- |
| [Dueño de tienda](https://maynenichollsnicolas.github.io/gochato-digitaltwins/) | Abre el diagnóstico y el plan de Luma en paralelo a la conversación. Pregunta por el retorno sobre gasto publicitario (ROAS) y marca los próximos pasos. |
| [Experta](https://maynenichollsnicolas.github.io/gochato-digitaltwins/expert-es.html) | Prueba un ajuste, compara versiones y simula la aprobación de la versión vigente. |

Luma y Elena son ficticias. El chat usa respuestas preparadas y las acciones se reinician al recargar. La interfaz también está disponible en inglés.

## Flujo del prototipo

1. La tienda describe su negocio y confirma el diagnóstico.
2. El asistente recoge objetivos y costos para calcular el ROAS exigido, el retorno sobre gasto publicitario necesario para que cada venta deje el margen deseado.
3. El asistente prepara la estructura de campañas y un plan de implementación.
4. Una experta revisa el plan y aprueba una versión concreta antes de entregarla a la tienda.

El prototipo local se construyó con Python, FastAPI y Jinja. Este repositorio contiene las vistas de demostración en HTML, el sistema visual de GoChato y las interacciones en JavaScript. Los documentos, cambios de versión y aprobaciones de la demo funcionan en el navegador.

## Ejecutar localmente

Desde la raíz del repositorio:

```sh
python3 -m http.server 8001 --bind 127.0.0.1 --directory docs
```

Abre [la demo local](http://127.0.0.1:8001/).
