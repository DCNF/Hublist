/**
 * Hub list HTTP/XML loading adapter. Thin layer over hub-model parsing.
 */

import { hubFromAttributes } from './hub-model.js';

function attributesToObject(attributes) {
    const result = {};
    for (const attribute of attributes) {
        result[attribute.name] = attribute.value;
    }
    return result;
}

export async function loadHubs(url) {
    const response = await fetch(url, { cache: 'no-cache' });
    if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
    }
    const text = await response.text();
    const xmlDoc = new DOMParser().parseFromString(text, 'application/xml');
    if (xmlDoc.getElementsByTagName('parsererror').length > 0) {
        throw new Error('Invalid hub list XML');
    }
    const hubs = Array.from(xmlDoc.getElementsByTagName('Hub'), (element) =>
        hubFromAttributes(attributesToObject(element.attributes))
    );
    const generated = xmlDoc.documentElement.getAttribute('Generated') ?? '';
    return { hubs, generated };
}
