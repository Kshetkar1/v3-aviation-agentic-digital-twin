#import <Foundation/Foundation.h>
#import <PDFKit/PDFKit.h>
#import <Vision/Vision.h>
#import <CoreGraphics/CoreGraphics.h>
#include <sys/resource.h>
void emit(NSDictionary *value) { NSData *data=[NSJSONSerialization dataWithJSONObject:value options:NSJSONWritingSortedKeys error:nil]; fwrite(data.bytes,1,data.length,stdout);fputc('\n',stdout);fflush(stdout); }
void fail(NSString *reason) {emit(@{@"kind":@"error",@"reason":reason});exit(2);}
static NSMutableSet *visited;
static NSMutableString *metadata;
static NSUInteger nodes=0,depth=0,decodedBytes=0,stringBytes=0;
static BOOL collectStrings=YES,scopeCollection=NO;
static void addString(NSString *s) {
 if(!s)return;
 stringBytes += [s lengthOfBytesUsingEncoding:NSUTF8StringEncoding];
 if(stringBytes>2000000)fail(@"pdf_capacity_limit");
 if(collectStrings){[metadata appendString:s];[metadata appendString:@"\n"];}
}
static void walk(CGPDFObjectRef object);
static void visitEntry(const char *key,CGPDFObjectRef value,void *info){
 NSString *k=[NSString stringWithUTF8String:key]?:@"";
 if(scopeCollection && ([@[@"Kids",@"Pages",@"P"] containsObject:k]))return;
 if([@[@"JavaScript",@"JS",@"AA",@"EmbeddedFiles",@"EF",@"AF",@"XFA",@"RichMediaContent",@"RichMediaSettings"] containsObject:k])fail(@"pdf_active_content");
 const char *name=NULL;
 if(CGPDFObjectGetValue(value,kCGPDFObjectTypeName,&name)){
  NSString *n=[NSString stringWithUTF8String:name]?:@"";
  if([k isEqualToString:@"Type"] && [n isEqualToString:@"Filespec"])fail(@"pdf_active_content");
  if([k isEqualToString:@"S"] && [@[@"JavaScript",@"Launch",@"SubmitForm",@"ImportData",@"GoToR",@"GoToE",@"Rendition",@"Movie",@"Sound",@"Hide",@"SetOCGState"] containsObject:n])fail(@"pdf_active_content");
  if([k isEqualToString:@"Subtype"] && [@[@"FileAttachment",@"RichMedia",@"Movie",@"Sound",@"3D"] containsObject:n])fail(@"pdf_active_content");
 }
 walk(value);
}
static void walk(CGPDFObjectRef object){
 if(!object)return;
 if(++nodes>100000 || ++depth>100)fail(@"pdf_capacity_limit");
 NSValue *pointer=[NSValue valueWithPointer:object];
 if([visited containsObject:pointer]){depth--;return;}[visited addObject:pointer];
 switch(CGPDFObjectGetType(object)){
  case kCGPDFObjectTypeString:{CGPDFStringRef string=NULL;CGPDFObjectGetValue(object,kCGPDFObjectTypeString,&string);CFStringRef text=CGPDFStringCopyTextString(string);if(text){addString((__bridge NSString*)text);CFRelease(text);}break;}
  case kCGPDFObjectTypeArray:{CGPDFArrayRef array=NULL;CGPDFObjectGetValue(object,kCGPDFObjectTypeArray,&array);for(size_t i=0;i<CGPDFArrayGetCount(array);i++){CGPDFObjectRef child=NULL;CGPDFArrayGetObject(array,i,&child);walk(child);}break;}
  case kCGPDFObjectTypeDictionary:{CGPDFDictionaryRef dictionary=NULL;CGPDFObjectGetValue(object,kCGPDFObjectTypeDictionary,&dictionary);
   const char *type=NULL;CGPDFDictionaryGetName(dictionary,"Type",&type);
   if(scopeCollection && type && ((!strcmp(type,"Pages")) || (!strcmp(type,"Page"))))break;
   CGPDFDictionaryApplyFunction(dictionary,visitEntry,NULL);break;}
  case kCGPDFObjectTypeStream:{CGPDFStreamRef stream=NULL;CGPDFObjectGetValue(object,kCGPDFObjectTypeStream,&stream);CGPDFDictionaryRef dictionary=CGPDFStreamGetDictionary(stream);CGPDFDictionaryApplyFunction(dictionary,visitEntry,NULL);CGPDFObjectRef external=NULL;if(CGPDFDictionaryGetObject(dictionary,"F",&external))fail(@"pdf_active_content");const char *subtype=NULL;CGPDFDictionaryGetName(dictionary,"Subtype",&subtype);
   if(!subtype || strcmp(subtype,"Image")!=0){CGPDFDataFormat format;CFDataRef data=CGPDFStreamCopyData(stream,&format);if(data){decodedBytes+=CFDataGetLength(data);if(decodedBytes>8000000)fail(@"pdf_capacity_limit");NSString *text=[[NSString alloc]initWithData:(__bridge NSData*)data encoding:NSUTF8StringEncoding];if(text)addString(text);CFRelease(data);}}break;}
  default:break;
 }
 depth--;
}
static void resetWalk(void){visited=[NSMutableSet new];nodes=0;depth=0;decodedBytes=0;stringBytes=0;}
static void preflight(NSURL *url,NSArray<NSNumber*> *selection){
 CGPDFDocumentRef document=CGPDFDocumentCreateWithURL((__bridge CFURLRef)url);if(!document)fail(@"pdf_unreadable");
 if(CGPDFDocumentIsEncrypted(document))fail(@"pdf_encrypted");
 size_t pages=CGPDFDocumentGetNumberOfPages(document);if(pages<1 || pages>150)fail(@"pdf_capacity_limit");
 for(NSNumber *number in selection){if(number.unsignedIntegerValue>pages)fail(@"pdf_invalid_pages");}
 size_t totalPixels=0;
 for(size_t i=1;i<=pages;i++){
  CGPDFPageRef page=CGPDFDocumentGetPage(document,i);CGRect box=CGPDFPageGetBoxRect(page,kCGPDFMediaBox);
  double width=ceil(box.size.width*150.0/72.0),height=ceil(box.size.height*150.0/72.0);
  if(!isfinite(width)||!isfinite(height)||width<1||height<1||width>10000||height>10000||width*height>20000000)fail(@"pdf_capacity_limit");
  totalPixels+=(size_t)(width*height);if(totalPixels>300000000)fail(@"pdf_capacity_limit");
 }
 resetWalk();metadata=[NSMutableString new];collectStrings=(selection==nil);
 CGPDFDictionaryRef catalog=CGPDFDocumentGetCatalog(document),info=CGPDFDocumentGetInfo(document);
 if(catalog)CGPDFDictionaryApplyFunction(catalog,visitEntry,NULL);if(info)CGPDFDictionaryApplyFunction(info,visitEntry,NULL);
 if(selection){
  resetWalk();collectStrings=YES;scopeCollection=YES;
  if(info)CGPDFDictionaryApplyFunction(info,visitEntry,NULL);
  CGPDFObjectRef globalMetadata=NULL;if(catalog && CGPDFDictionaryGetObject(catalog,"Metadata",&globalMetadata))walk(globalMetadata);
  CGPDFObjectRef language=NULL;if(catalog && CGPDFDictionaryGetObject(catalog,"Lang",&language))walk(language);
  for(NSNumber *number in selection){
   CGPDFDictionaryRef page=CGPDFPageGetDictionary(CGPDFDocumentGetPage(document,number.unsignedIntegerValue));
   // Page content/resources are extracted through that page's native text and
   // rendered OCR, never by copying shared or unselected raw content streams.
   CGPDFObjectRef pageMetadata=NULL;if(CGPDFDictionaryGetObject(page,"Metadata",&pageMetadata))walk(pageMetadata);
   CGPDFObjectRef annotations=NULL;if(CGPDFDictionaryGetObject(page,"Annots",&annotations))walk(annotations);
  }
 }
 CGPDFDocumentRelease(document);
}
int main(int argc,const char *argv[]) {
 struct rlimit core={0,0},files={64,64},output={8*1024*1024,8*1024*1024},cpu={120,121};
 if(setrlimit(RLIMIT_CORE,&core)||setrlimit(RLIMIT_NOFILE,&files)||setrlimit(RLIMIT_FSIZE,&output)||setrlimit(RLIMIT_CPU,&cpu))return 2;
 @autoreleasepool {
 if(argc!=2 && argc!=3) fail(@"invalid_arguments");
 NSMutableArray<NSNumber*> *selection=nil;
 if(argc==3){
  selection=[NSMutableArray new];NSInteger previous=0;
  for(NSString *part in [[NSString stringWithUTF8String:argv[2]] componentsSeparatedByString:@","]){
   NSScanner *scanner=[NSScanner scannerWithString:part];NSInteger value=0;
   if(![scanner scanInteger:&value] || !scanner.isAtEnd || value<=previous || value>150)fail(@"pdf_invalid_pages");
   [selection addObject:@(value)];previous=value;
  }
  if(selection.count==0)fail(@"pdf_invalid_pages");
 }
 NSURL *url=[NSURL fileURLWithPath:[NSString stringWithUTF8String:argv[1]]];preflight(url,selection);
 PDFDocument *doc=[[PDFDocument alloc] initWithURL:url];
 if(!doc)fail(@"pdf_unreadable");if(doc.isEncrypted)fail(@"pdf_encrypted");
 if(doc.pageCount<1||doc.pageCount>150)fail(@"pdf_capacity_limit");
 NSTimeInterval start=NSDate.timeIntervalSinceReferenceDate;
 size_t totalPixels=0,textBytes=0;
 if(!selection){selection=[NSMutableArray new];for(NSUInteger i=1;i<=doc.pageCount;i++)[selection addObject:@(i)];}
 emit(@{@"kind":@"header",@"pages":@(selection.count),@"document_pages":@(doc.pageCount),@"page_numbers":selection,@"scope":argc==3?@"selected_pages":@"whole_document",@"screening_metadata":metadata});
 for(NSNumber *pageNumber in selection) {@autoreleasepool {
  NSUInteger index=pageNumber.unsignedIntegerValue-1;
  if(NSDate.timeIntervalSinceReferenceDate-start>170)fail(@"pdf_capacity_limit");
  NSTimeInterval pageStart=NSDate.timeIntervalSinceReferenceDate;
  PDFPage *page=[doc pageAtIndex:index];if(!page)fail(@"pdf_unreadable");
  CGRect box=[page boundsForBox:kPDFDisplayBoxMediaBox];double scale=150.0/72.0;
  size_t width=ceil(box.size.width*scale),height=ceil(box.size.height*scale);
  if(width<1||height<1||width>10000||height>10000||width*height>20000000)fail(@"pdf_capacity_limit");
  totalPixels+=width*height;if(totalPixels>300000000)fail(@"pdf_capacity_limit");
  CGColorSpaceRef color=CGColorSpaceCreateDeviceRGB();
  CGContextRef context=CGBitmapContextCreate(NULL,width,height,8,width*4,color,(CGBitmapInfo)kCGImageAlphaPremultipliedLast);CGColorSpaceRelease(color);if(!context)fail(@"pdf_unreadable");
  CGContextSetRGBFillColor(context,1,1,1,1);CGContextFillRect(context,CGRectMake(0,0,width,height));
  CGContextScaleCTM(context,scale,scale);CGContextTranslateCTM(context,-box.origin.x,-box.origin.y);[page drawWithBox:kPDFDisplayBoxMediaBox toContext:context];
  CGImageRef image=CGBitmapContextCreateImage(context);if(!image)fail(@"pdf_unreadable");
  VNRecognizeTextRequest *request=[VNRecognizeTextRequest new];request.recognitionLevel=VNRequestTextRecognitionLevelAccurate;request.usesCPUOnly=YES;request.usesLanguageCorrection=NO;request.recognitionLanguages=@[@"en-US"];
  VNImageRequestHandler *handler=[[VNImageRequestHandler alloc]initWithCGImage:image options:@{}];
  NSError *error=nil;BOOL ok=[handler performRequests:@[request] error:&error];CGImageRelease(image);CGContextRelease(context);if(!ok)fail(@"pdf_ocr_failed");
  NSMutableArray *regions=[NSMutableArray new],*lines=[NSMutableArray new];
  for(VNRecognizedTextObservation *observation in request.results){VNRecognizedText *candidate=[observation topCandidates:1].firstObject;if(!candidate)continue;CGRect b=observation.boundingBox;[regions addObject:@{@"text":candidate.string,@"confidence":@(candidate.confidence),@"box":@[@(b.origin.x),@(b.origin.y),@(b.size.width),@(b.size.height)]}];[lines addObject:candidate.string];}
  NSString *ocr=[lines componentsJoinedByString:@"\n"],*native=page.string?:@"";
  textBytes+=[native lengthOfBytesUsingEncoding:NSUTF8StringEncoding]+[ocr lengthOfBytesUsingEncoding:NSUTF8StringEncoding];if(textBytes>2000000)fail(@"pdf_capacity_limit");
  NSMutableArray *annotations=[NSMutableArray new];for(PDFAnnotation *a in page.annotations){[annotations addObject:@{@"type":a.type?:@"",@"contents":a.contents?:@"",@"value":a.widgetStringValue?:@""}];}
  emit(@{@"kind":@"page",@"page":@(index+1),@"native":native,@"ocr":ocr,@"ocr_regions":regions,@"annotations":annotations,@"pixels":@(width*height),@"seconds":@(NSDate.timeIntervalSinceReferenceDate-pageStart)});
 }}
 emit(@{@"kind":@"complete",@"pages":@(selection.count),@"pixels":@(totalPixels),@"text_bytes":@(textBytes),@"seconds":@(NSDate.timeIntervalSinceReferenceDate-start)});
 return 0;
}}
