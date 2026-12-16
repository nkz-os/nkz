/**
 * Copyright 2025 NKZ Platform (Nekazari)
 * Licensed under Apache-2.0
 */

/** Texts of the field, to merge into the module's own namespace under `productPicker` (i18next format). */
const es = {
  search: 'Busca por nombre, materia activa o nº de registro',
  number: 'Nº de registro',
  change: 'Cambiar producto',
  results: 'Productos del registro oficial',
  count: 'Resultados: {{total}}',
  more: 'Se ven {{shown}} de {{total}}. Escribe más para acotar.',
  none: 'Ningún producto coincide. Puedes dejar el nombre escrito y poner el número a mano.',
  loading: 'Cargando el catálogo de productos…',
  failed: 'No se ha podido cargar el catálogo. Puedes escribir el producto a mano.',
  retry: 'Reintentar',
  old: 'Sin conexión con el catálogo: se usa la copia del {{date}}.',
  coverageFailed: 'No se ha podido leer qué productos están autorizados para este cultivo.',
  cropUnknown: 'Este cultivo no está en la lista del MAPA: no se puede decir qué productos tiene autorizados.',
  source: 'Fuente: {{source}}. Datos del {{date}}.',
  group: {
    number: 'Ese nº de registro',
    used: 'Ya usados',
    crop: 'Autorizados para el cultivo',
    doubtful: 'Autorizados, según el tipo de cultivo',
    unlisted: 'Autorizados, sin uso en este cultivo',
    authorised: 'Autorizados',
    retired: 'Cancelados o suspendidos',
    similar: 'Parecidos: comprueba el nombre',
  },
  state: {
    autorizado: 'Autorizado',
    cancelado: 'Cancelado',
    suspendido: 'Suspendido',
    unknown: 'No consta en el catálogo',
    saleLimit: 'venta hasta {{date}}',
    unlisted: 'sin uso en este cultivo',
    doubtful: 'según el tipo de cultivo',
  },
  notice: {
    numberMissing: 'Falta el nº de registro. Elige el producto de la lista o escribe el número.',
    numberRemoved: 'Has cambiado el nombre y se ha quitado el número {{number}}.',
    undo: 'Deshacer',
    nameIsProduct: 'Ese nombre es el del producto {{number}}.',
    numberIsOther: 'El número {{number}} es de {{name}}.',
    use: 'Usar {{name}}',
    numberUnknown: 'Ese número no consta en el catálogo del MAPA del {{date}}.',
  },
};

const en: typeof es = {
  search: 'Search by name, active substance or registration number',
  number: 'Registration number',
  change: 'Change product',
  results: 'Products of the official register',
  count: 'Results: {{total}}',
  more: 'Showing {{shown}} of {{total}}. Type more to narrow it down.',
  none: 'No product matches. You can leave the name typed and enter the number by hand.',
  loading: 'Loading the product catalogue…',
  failed: 'The catalogue could not be loaded. You can type the product by hand.',
  retry: 'Try again',
  old: 'The catalogue cannot be reached: using the copy of {{date}}.',
  coverageFailed: 'Which products are authorised for this crop could not be read.',
  cropUnknown: 'This crop is not in the MAPA list: its authorised products are not known.',
  source: 'Source: {{source}}. Data of {{date}}.',
  group: {
    number: 'That registration number',
    used: 'Used before',
    crop: 'Authorised for the crop',
    doubtful: 'Authorised, depending on the type of crop',
    unlisted: 'Authorised, with no use on this crop',
    authorised: 'Authorised',
    retired: 'Cancelled or suspended',
    similar: 'Similar: check the name',
  },
  state: {
    autorizado: 'Authorised',
    cancelado: 'Cancelled',
    suspendido: 'Suspended',
    unknown: 'Not in the catalogue',
    saleLimit: 'sale until {{date}}',
    unlisted: 'no use on this crop',
    doubtful: 'depending on the type of crop',
  },
  notice: {
    numberMissing: 'The registration number is missing. Choose the product from the list or type the number.',
    numberRemoved: 'You changed the name, so the number {{number}} was removed.',
    undo: 'Undo',
    nameIsProduct: 'That is the name of product {{number}}.',
    numberIsOther: 'Number {{number}} belongs to {{name}}.',
    use: 'Use {{name}}',
    numberUnknown: 'That number is not in the MAPA catalogue of {{date}}.',
  },
};

export const productPickerLocales = { es, en };
