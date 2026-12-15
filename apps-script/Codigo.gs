/**
 * Radar: recibe los negocios desde GitHub Actions y los agrega a la hoja "Leads".
 *
 * Instalación (una sola vez):
 * 1. En tu hoja de Google: Extensiones > Apps Script. Pega este código.
 * 2. Configuración del proyecto (ícono de engranaje) > Propiedades del script:
 *    agrega la propiedad TOKEN con una clave larga que inventes.
 * 3. Implementar > Nueva implementación > Aplicación web.
 *    Ejecutar como: Yo. Quién tiene acceso: Cualquier persona.
 * 4. Copia la URL de la aplicación web. Esa URL y el TOKEN van como secretos en GitHub.
 *
 * Los negocios que ya están en la hoja (misma "clave") no se repiten, así puedes
 * buscar lo mismo dos veces sin duplicar filas ni borrar tus notas.
 */

var NOMBRE_HOJA = 'Leads';

function doPost(e) {
  var bloqueo = LockService.getScriptLock();
  bloqueo.waitLock(30000);
  try {
    var datos = JSON.parse(e.postData.contents);
    var tokenEsperado = PropertiesService.getScriptProperties().getProperty('TOKEN');
    if (!tokenEsperado || datos.token !== tokenEsperado) {
      return responder({ ok: false, error: 'token inválido' });
    }

    var columnas = datos.columnas || [];
    var filas = datos.filas || [];
    var hoja = obtenerHoja(columnas);

    var encabezados = hoja.getRange(1, 1, 1, hoja.getLastColumn()).getValues()[0];
    var colClave = encabezados.indexOf('clave');
    var existentes = {};
    if (hoja.getLastRow() > 1 && colClave >= 0) {
      hoja.getRange(2, colClave + 1, hoja.getLastRow() - 1, 1).getValues()
        .forEach(function (f) { existentes[String(f[0])] = true; });
    }

    var nuevas = [];
    var repetidos = 0;
    filas.forEach(function (fila) {
      var clave = String(fila.clave || '');
      if (!clave || existentes[clave]) { repetidos++; return; }
      existentes[clave] = true;
      nuevas.push(encabezados.map(function (col) {
        var valor = fila[col];
        return valor === undefined || valor === null ? '' : valor;
      }));
    });

    if (nuevas.length) {
      hoja.getRange(hoja.getLastRow() + 1, 1, nuevas.length, encabezados.length).setValues(nuevas);
    }
    return responder({ ok: true, nuevos: nuevas.length, repetidos: repetidos });
  } catch (error) {
    return responder({ ok: false, error: String(error) });
  } finally {
    bloqueo.releaseLock();
  }
}

function obtenerHoja(columnas) {
  var libro = SpreadsheetApp.getActiveSpreadsheet();
  var hoja = libro.getSheetByName(NOMBRE_HOJA);
  if (!hoja) {
    hoja = libro.insertSheet(NOMBRE_HOJA);
  }
  if (hoja.getLastRow() === 0 && columnas.length) {
    hoja.getRange(1, 1, 1, columnas.length).setValues([columnas]).setFontWeight('bold');
    hoja.setFrozenRows(1);
  }
  return hoja;
}

function responder(objeto) {
  return ContentService.createTextOutput(JSON.stringify(objeto))
    .setMimeType(ContentService.MimeType.JSON);
}
