// Localise authored UI literals before the JSX compiler erases their context.
// Keep identifiers, user input, storage models and protocol values verbatim.
const captions = new Set([
  'title', 'label', 'aria-label', 'aria-description', 'alt', 'placeholder', 'description',
  'message', 'detail', 'confirmLabel', 'cancelLabel', 'subtitle', 'heading', 'emptyLabel',
  'ariaLabel', 'instruction', 'text',
]);
const entities = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: '\u00a0' };

function decode(text) {
  return text.replace(/&(amp|lt|gt|quot|apos|nbsp);/g, (_, name) => entities[name]);
}

function jsxText(raw) {
  const lines = raw.replace(/\r/g, '').split('\n');
  return lines.map((line, index) => {
    if (index > 0) line = line.trimStart();
    if (index < lines.length - 1) line = line.trimEnd();
    return line;
  }).filter(Boolean).join(' ');
}

export function localize(ts) {
  return {
    name: 'artemis-ui-messages',
    enforce: 'pre',
    transform(source, filename) {
      if (!/\/ui\/src\/.*\.(tsx|ts)$/.test(filename)) return;
      const tsx = filename.endsWith('.tsx');
      const tree = ts.createSourceFile(filename, source, ts.ScriptTarget.Latest, true,
        tsx ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
      const edits = [];

      function add(node, message, braces = false, args = []) {
        if (!/[a-z]/i.test(message)) return;
        const call = '__artemisText(' + [JSON.stringify(message), ...args].join(', ') + ')';
        const start = ts.isJsxText(node) ? node.pos : node.getStart(tree);
        edits.push({ start, end: node.end, code: braces ? '{' + call + '}' : call });
      }

      function literal(node, attribute = false) {
        if (!node) return;
        if (ts.isStringLiteralLike(node)) {
          add(node, attribute ? decode(node.text) : node.text, attribute);
        } else if (ts.isParenthesizedExpression(node)) {
          literal(node.expression);
        } else if (ts.isConditionalExpression(node)) {
          literal(node.whenTrue);
          literal(node.whenFalse);
        } else if (ts.isBinaryExpression(node) && [
          ts.SyntaxKind.BarBarToken, ts.SyntaxKind.QuestionQuestionToken, ts.SyntaxKind.AmpersandAmpersandToken,
        ].includes(node.operatorToken.kind)) {
          literal(node.right);
        } else if (ts.isTemplateExpression(node)) {
          let message = node.head.text;
          const args = node.templateSpans.map(({ expression, literal }, index) => {
            message += '{' + index + '}' + literal.text;
            return '(' + expression.getText(tree) + ')';
          });
          add(node, message, false, args);
        }
      }

      function visit(node) {
        if (ts.isJsxText(node)) {
          add(node, decode(jsxText(node.getFullText(tree))), true);
        } else if (ts.isJsxAttribute(node) && captions.has(node.name.getText(tree))) {
          if (node.initializer && ts.isJsxExpression(node.initializer)) literal(node.initializer.expression);
          else literal(node.initializer, true);
        } else if (ts.isJsxExpression(node) && !ts.isJsxAttribute(node.parent)) {
          literal(node.expression);
        } else if (ts.isPropertyAssignment(node) && captions.has(node.name.getText(tree))) {
          // Presentation descriptors have an icon, activation handler or stable
          // choice value. Never translate a preset's stored description.
          const presentation = node.parent.properties.some(p => p.name &&
            ['icon', 'onClick', 'onSelect', 'value', 'instruction'].includes(p.name.getText(tree)));
          const progress = node.parent.parent && ts.isCallExpression(node.parent.parent) &&
            /(?:AppProgress|finishBoot)$/.test(node.parent.parent.expression.getText(tree));
          if (progress || presentation || /\/(JamHelp|LedCalibration)\.tsx$/.test(filename)) literal(node.initializer);
        } else if (tsx && ts.isVariableDeclaration(node) && /(?:[Ll]abel|[Tt]itle|[Ii]nstruction|[Dd]escription)$/.test(node.name.getText(tree))) {
          literal(node.initializer);
        } else if (tsx && ts.isCallExpression(node) && /^set(?:Status|Preview|Warning|Title|\w*Error)$/.test(node.expression.getText(tree))) {
          literal(node.arguments[0]);
        }
        ts.forEachChild(node, visit);
      }

      visit(tree);
      if (!edits.length) return;
      // Apply from the end so original source offsets remain valid.
      let boundary = source.length;
      for (const { start, end, code } of edits.sort((a, b) => b.start - a.start)) {
        if (end > boundary) continue;
        source = source.slice(0, start) + code + source.slice(end);
        boundary = start;
      }
      return { code: "import { translate as __artemisText } from '@artemis-i18n';\n" + source, map: null };
    },
  };
}
