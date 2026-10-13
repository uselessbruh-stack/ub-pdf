const { execFile } = require('child_process');
const { promisify } = require('util');
const path = require('path');
const fs = require('fs');

const execFileAsync = promisify(execFile);

// Path to converter executable - works in both dev and packaged app
const getResourcePath = (relativePath) => {
    // In packaged app, __dirname is inside app.asar
    const isPackaged = __dirname.includes('app.asar');
    if (isPackaged && process.resourcesPath) {
        return path.join(process.resourcesPath, relativePath);
    }
    // Development mode - go up from operations folder to project root
    return path.join(__dirname, '..', relativePath);
};

// Detect system architecture and resolve converter path with fallback
function resolveConverterPath() {
    const is64Bit = process.arch === 'x64';

    // Try arch-specific exe first, then generic fallback
    const candidates = is64Bit
        ? ['converter64.exe', 'converter.exe']
        : ['converter32.exe', 'converter.exe'];

    for (const exe of candidates) {
        const fullPath = getResourcePath(`executables/${exe}`);
        if (fs.existsSync(fullPath)) {
            return fullPath;
        }
    }

    // Return the preferred path (for error messaging even if it doesn't exist)
    return getResourcePath(`executables/${candidates[0]}`);
}

const CONVERTER_PATH = resolveConverterPath();

// Conversion timeout (5 minutes)
const CONVERSION_TIMEOUT_MS = 5 * 60 * 1000;

// Valid conversion types and their descriptions
const CONVERSION_INFO = {
    'pdf-to-word':  { input: '.pdf',  output: '.docx', description: 'Extracts text, formatting, and tables from PDF into an editable Word document' },
    'pdf-to-excel': { input: '.pdf',  output: '.xlsx', description: 'Extracts tables and data from PDF into an Excel spreadsheet' },
    'pdf-to-ppt':   { input: '.pdf',  output: '.pptx', description: 'Converts each PDF page into a PowerPoint slide with text content' },
    'pdf-to-html':  { input: '.pdf',  output: '.html', description: 'Converts PDF to a styled HTML document preserving text and table formatting' },
    'word-to-pdf':  { input: '.docx', output: '.pdf',  description: 'Converts Word document to PDF preserving text formatting and tables' },
    'excel-to-pdf': { input: '.xlsx', output: '.pdf',  description: 'Converts Excel spreadsheet to PDF with formatted tables' },
    'ppt-to-pdf':   { input: '.pptx', output: '.pdf',  description: 'Converts PowerPoint presentation to PDF' },
    'html-to-pdf':  { input: '.html', output: '.pdf',  description: 'Converts HTML page to PDF with headings, paragraphs, and tables' },
};

/**
 * Format bytes into a human-readable string
 */
function formatFileSize(bytes) {
    if (bytes === 0) return '0 B';
    const units = ['B', 'KB', 'MB', 'GB'];
    const k = 1024;
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + units[i];
}

/**
 * Convert files between different formats
 * @param {string} conversionType - Type of conversion (pdf-to-word, word-to-pdf, etc.)
 * @param {string} inputPath - Path to input file
 * @param {string} outputPath - Path to save converted file
 * @returns {Promise<Object>} Conversion result
 */
async function convert(conversionType, inputPath, outputPath) {
    try {
        // Validate conversion type
        if (!CONVERSION_INFO[conversionType]) {
            const validTypes = Object.keys(CONVERSION_INFO).join(', ');
            throw new Error(`Invalid conversion type: "${conversionType}". Valid types: ${validTypes}`);
        }

        // Check if converter exists
        if (!fs.existsSync(CONVERTER_PATH)) {
            const instructions = `
Converter executable not found!

Location checked: ${CONVERTER_PATH}

To fix this, build the converter by running:
  build_converter.bat

Or manually:
  cd python_converter
  pip install -r requirements_lite.txt
  pip install pyinstaller
  pyinstaller converter_lite.py --name converter64 --distpath ../executables --onefile

This will create the converter executable needed for PDF conversions.
            `.trim();
            throw new Error(instructions);
        }

        // Validate input file exists
        if (!fs.existsSync(inputPath)) {
            throw new Error(`Input file not found: "${path.basename(inputPath)}"`);
        }

        // Validate input file is not empty
        const inputStats = fs.statSync(inputPath);
        if (inputStats.size === 0) {
            throw new Error(`Input file "${path.basename(inputPath)}" is empty (0 bytes).`);
        }

        // Validate input file extension matches conversion type
        const expectedExt = CONVERSION_INFO[conversionType].input;
        const actualExt = path.extname(inputPath).toLowerCase();
        if (actualExt !== expectedExt) {
            throw new Error(`Expected a ${expectedExt} file for ${conversionType} conversion, but got "${actualExt}".`);
        }

        // Ensure output directory exists
        const outputDir = path.dirname(outputPath);
        if (!fs.existsSync(outputDir)) {
            fs.mkdirSync(outputDir, { recursive: true });
        }

        // Execute converter with timeout
        const { stdout, stderr } = await execFileAsync(CONVERTER_PATH, [
            conversionType,
            inputPath,
            outputPath
        ], {
            timeout: CONVERSION_TIMEOUT_MS,
            maxBuffer: 10 * 1024 * 1024, // 10MB buffer for large outputs
        });

        // Check stdout for SUCCESS indicator from Python converter
        const hasSuccess = stdout && stdout.includes('SUCCESS:');

        // Check if output file was actually created
        if (!fs.existsSync(outputPath)) {
            // Try to extract a meaningful error from stderr
            const errorDetail = stderr ? stderr.trim().split('\n').pop() : '';
            const errorHint = errorDetail || (stdout || 'Unknown error');
            throw new Error(`Conversion failed — output file was not created. Detail: ${errorHint}`);
        }

        // Check output file is not empty
        const outputStats = fs.statSync(outputPath);
        if (outputStats.size === 0) {
            // Clean up the empty file
            try { fs.unlinkSync(outputPath); } catch (e) { /* ignore */ }
            throw new Error('Conversion produced an empty output file. The input file may not contain convertible content.');
        }

        // Get file sizes for result reporting
        const inputSize = inputStats.size;
        const outputSize = outputStats.size;

        // Log any stderr warnings (non-fatal)
        if (stderr && stderr.trim()) {
            console.warn(`Converter warnings for ${conversionType}:`, stderr.trim());
        }

        return {
            success: true,
            inputSize,
            outputSize,
            inputSizeFormatted: formatFileSize(inputSize),
            outputSizeFormatted: formatFileSize(outputSize),
            outputPath,
            conversionType,
            message: hasSuccess ? stdout.trim() : 'Conversion completed successfully'
        };
    } catch (error) {
        console.error('Conversion error:', error);

        // Handle timeout
        if (error.killed || error.signal === 'SIGTERM') {
            throw new Error(
                `Conversion timed out after ${CONVERSION_TIMEOUT_MS / 60000} minutes. ` +
                `The file may be too large or complex for this conversion type. ` +
                `Try with a smaller file.`
            );
        }

        // Handle permission errors
        if (error.code === 'EACCES' || error.code === 'EPERM' || error.code === 'EBUSY' ||
            error.message.includes('Permission denied') || error.message.includes('Errno 13')) {
            const fileName = path.basename(outputPath);
            throw new Error(
                `Cannot save "${fileName}": File is open in another program or you don't have write permissions. ` +
                `Please close the file and try again.`
            );
        }

        // Handle corrupted file errors
        if (error.message.includes('parse') || error.message.includes('corrupted') ||
            error.message.includes('invalid') || error.message.includes('damaged') ||
            error.message.includes('format') || error.message.includes('reading')) {
            throw new Error(
                `The file "${path.basename(inputPath)}" appears to be corrupted or invalid. ` +
                `Please check the file and try again.`
            );
        }

        // Handle file not found errors (converter exe missing)
        if (error.code === 'ENOENT' && error.path === CONVERTER_PATH) {
            throw new Error(
                `Converter not found at "${CONVERTER_PATH}". ` +
                `Run build_converter.bat to build it.`
            );
        }

        // Handle password protected files
        if (error.message.includes('password') || error.message.includes('encrypted')) {
            throw new Error('The file is password-protected. Please unlock it first using the Unlock PDF tool.');
        }

        // Handle converter exit code errors — try to extract message from stderr
        if (error.stderr && error.stderr.trim()) {
            const stderrLines = error.stderr.trim().split('\n');
            // Look for the ERROR: line from our Python converter
            const errorLine = stderrLines.find(l => l.includes('ERROR:')) || stderrLines[stderrLines.length - 1];
            throw new Error(`Conversion failed: ${errorLine}`);
        }

        // If the error already has a useful message, pass it through
        if (error.message.includes('not found') || error.message.includes('timed out') ||
            error.message.includes('Converter') || error.message.includes('Invalid conversion')) {
            throw error;
        }

        throw new Error(`Failed to convert file: ${error.message}`);
    }
}

// Export both the function and the conversion info for use by the UI
convert.CONVERSION_INFO = CONVERSION_INFO;
convert.formatFileSize = formatFileSize;

module.exports = convert;
