# Conclusiones

## Calidad estática

El análisis detectó complejidad excesiva en la selección de filtros y
demasiados retornos en el controlador HTTP. Las dos refactorizaciones
conservaron los resultados del motor y el contrato del trabajador,
respectivamente. SonarQube confirmó ambas correcciones. Al importar la
cobertura de las pruebas, el Quality Gate aprobó con 93,0 % de
cobertura del código nuevo. [Resultados y capturas](03-despliegue.md#análisis-estático-con-sonarqube)