// Import the same module URL as Quick Edit, including on standalone pages.
import {bindField} from './recipe-preview-unit.js';

window.bindIngredientUnitPicker = bindField;
const selector = 'input[data-unit-picker]';
document.querySelectorAll(selector).forEach(bindField);
// Dynamic rows (alternative choices, shopping totals and cloned forms).
document.addEventListener('focus', event => {
    if (event.target.matches?.(selector)) bindField(event.target);
}, true);
