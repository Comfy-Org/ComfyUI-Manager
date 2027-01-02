export function $el(tag, props = {}, children = []) {
	if(Array.isArray(props)) {
		[props, children] = [{}, props];
	}
	const [name, ...classes] = tag.split(".");
	const { parent, style, ...rest } = props;
	const element = Object.assign(document.createElement(name), rest);
	element.classList.add(...classes);
	Object.assign(element.style, style);
	element.append(...[children].flat());
	parent?.append(element);
	return element;
}
