/**
 * Copyright 2025 NKZ Platform (Nekazari)
 * Licensed under Apache-2.0
 */

export {
  CatalogueInvalid, digitsOf, fold, productOfName, productOfNumber, readCompact, readCoverage,
  type Catalogue, type Coverage, type Product, type UsedProduct,
} from './catalogue';
export {
  MAX_ROWS, MIN_QUERY, cropStanding, search, usableCoverage, usedProducts,
  type Found, type Group, type SearchInput,
} from './search';
export {
  choose, clear, leave, noticesOf, openField, recognise, typeName, typeNumber, undoRemoval,
  type FieldState, type Notice, type ProductValue,
} from './field';
export {
  CatalogueStore, RECHECK_MS,
  type CatalogueSource, type CatalogueState, type CatalogueStorage, type CoverageState,
} from './store';
export { productPickerLocales } from './locales';
